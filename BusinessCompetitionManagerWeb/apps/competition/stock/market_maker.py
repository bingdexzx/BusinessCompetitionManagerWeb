"""做市商挂单生成：按用户委托量调节干预强度，反偏置与价差。"""

from __future__ import annotations

import importlib
import json
import logging
import math
import random
import threading
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation, localcontext
from typing import Iterable
from django.db import connection, connections, transaction
from django.utils import timezone
from apps.common.context import get_competition_alias
logger = logging.getLogger("gipfel")
from .pricing import (
    add_fluctuation,
    clamp,
    round2,
)
from .fundamentals import (
    calculate_fundamental_score,
)

def generate_market_maker_orders(
    stock,
    competition_id: int,
    stock_config: dict,
    mm_override: dict | None = None,
    consecutive_up: int = 0,
    consecutive_down: int = 0,
    last_change: float = 0.0,
    field_map: dict | None = None,
    all_stocks: list | None = None,
) -> tuple[int, bool]:
    """AI 做市商：为指定股票生成买卖挂单，返回 (生成订单数, 是否干预)。

    报价中心 = 基本面/相对排名评分 + 反向动量偏置（涨→下移、跌→上移，抑制追涨杀跌）；
    再叠加波动自适应价差（封顶 2 倍）、连续封板回归锚干预与自成交。
    """
    from .models import StockFundsAccount, StockHolding, StockOrder

    enabled = (mm_override or {}).get("enabled", True)
    if not enabled:
        return 0, False

    # 用户交易越活跃，做市商干预越少
    mm_intensity = (mm_override or {}).get("intensity", 1.0)

    base_spread_pct = stock_config.get("mmSpreadPct", 0.02)
    base_levels = stock_config.get("mmLevels", 3)
    base_skew_pct = stock_config.get("mmSkewPct", 0.02)
    base_depth_pct = stock_config.get("mmDepthPct", 0.001)

    # 波动后 clamp 到 ±30%，防止多次叠加后偏离过大
    spread_pct = clamp(add_fluctuation(base_spread_pct, 0.15), base_spread_pct * 0.7, base_spread_pct * 1.3)
    levels = max(1, min(10, int(round(add_fluctuation(base_levels, 0.1)))))
    skew_pct = clamp(add_fluctuation(base_skew_pct, 0.2), base_skew_pct * 0.7, base_skew_pct * 1.3)
    depth_pct = clamp(add_fluctuation(base_depth_pct, 0.25), base_depth_pct * 0.7, base_depth_pct * 1.3)

    override_base = (mm_override or {}).get("baseQuantity")
    if override_base is not None:
        base_quantity = override_base
    else:
        calculated_quantity = int(round(Decimal(str(stock.total_shares or 0)) * 10000 * Decimal(str(depth_pct))))
        base_quantity = max(
            stock_config["mmMinQty"],
            min(
                stock_config["mmMaxQty"],
                int(round(add_fluctuation(float(calculated_quantity), 0.2))),  # 数量波动±20%
            ),
        )

    mm_self_trade_pct = add_fluctuation(stock_config.get("mmSelfTradePct", 0.005), 0.3)  # 偏移±30%
    mm_self_trade_qty_pct = add_fluctuation(stock_config.get("mmSelfTradeQtyPct", 0.1), 0.2)  # 数量±20%

    base_price = stock.current_price
    if base_price <= 0:
        return 0, False

    fundamental_score = calculate_fundamental_score(stock, all_stocks)

    # 波动自适应价差：|上轮涨跌| 越大价差越宽（封顶 2 倍）
    vol_scale = 1 + min(1.0, abs(last_change) / 10.0)
    spread_eff = spread_pct * vol_scale

    # 动量偏置：涨 → 报价下移，跌 → 上移（反向操作，抑制追涨杀跌）；封板时放大
    momentum_skew = clamp(last_change / 10.0, -1.0, 1.0) * skew_pct
    if consecutive_up >= 1 or consecutive_down >= 1:
        momentum_skew *= 1.5

    fundamental_skew = fundamental_score * skew_pct * 0.2

    # 估值回归偏置：价格偏离初始价过远时产生回归力量
    init_price = float(getattr(stock, 'init_price', 0))
    current_price_float = float(stock.current_price)
    if init_price > 0:
        price_deviation = (current_price_float - init_price) / init_price
        regression_threshold = stock_config.get("mmRegressionThreshold", 0.25)
        regression_strength = stock_config.get("mmRegressionStrength", 0.3)

        if abs(price_deviation) > regression_threshold:
            regression_skew = -price_deviation * skew_pct * regression_strength
        else:
            regression_skew = 0.0
    else:
        regression_skew = 0.0

    # 动量 60% / 基本面 20% / 估值回归 20%
    skew = momentum_skew * 0.6 + fundamental_skew * 0.2 + regression_skew * 0.2

    # 限制偏置范围，避免过度偏移
    skew = clamp(skew, -skew_pct * 1.2, skew_pct * 1.2)

    # 随机利空/利好事件（独立概率，不互斥）：模拟真实市场的不确定性
    bad_news_prob = stock_config.get("mmBadNewsProb", 0.03)
    good_news_prob = stock_config.get("mmGoodNewsProb", 0.02)
    bad_news_impact = stock_config.get("mmBadNewsImpact", 0.06)
    good_news_impact = stock_config.get("mmGoodNewsImpact", 0.04)

    if random.random() < bad_news_prob:
        impact = random.uniform(bad_news_impact * 0.3, bad_news_impact * 1.2)
        skew -= impact * skew_pct
        logger.info(f"[stock] 做市商利空事件: stock={stock.code}, impact={impact:.3f}")

    if random.random() < good_news_prob:
        impact = random.uniform(good_news_impact * 0.3, good_news_impact * 1.2)
        skew += impact * skew_pct
        logger.info(f"[stock] 做市商利好事件: stock={stock.code}, impact={impact:.3f}")

    # 做市商资金账户（比赛归属即库归属，无需 competition_id）
    mm_account, _ = StockFundsAccount.objects.get_or_create(
        name="AI做市商",
        defaults={"owner_type": "COMPANY", "cash_balance": 1_000_000_000},
    )

    current_round = stock.round

    # 只撤做市商旧轮订单：跨轮仍在价格范围内的旧单由 advance_one_stock 统一筛选保留
    StockOrder.objects.filter(
        stock_id=stock.id,
        status="PENDING",
        funds_account_id=mm_account.id,
        round__lt=current_round,
    ).update(status="CANCELLED", updated_at=timezone.now())

    # 回归锚干预（连续封板 ≥ 3 轮）：挂大单对冲，量随连续轮数放大
    consec = max(consecutive_up, consecutive_down)
    need_intervene = (
        stock_config["interventionMode"] == "regression" and consec >= 3
    )
    intervention_qty = base_quantity * 2 * min(consec, 2) if need_intervene else 0

    total_sell_qty = sum(base_quantity * i for i in range(1, levels + 1))
    total_sell_qty += intervention_qty

    # 自成交：无人交易时主动制造价格波动
    self_trade_enabled = stock_config.get("mmSelfTradeEnabled", True)
    self_trade_pct = mm_self_trade_pct
    self_trade_qty_pct = mm_self_trade_qty_pct

    mm_holding = StockHolding.objects.filter(
        funds_account_id=mm_account.id, stock_id=stock.id
    ).first()
    current_shares = mm_holding.shares if mm_holding else 0
    need_shares = total_sell_qty - current_shares

    orders: list[StockOrder] = []

    if need_shares > 0:
        # 现金不足则按可用现金缩减建仓数量
        cost_per_share = round2(Decimal(str(base_price)))
        total_cost = cost_per_share * Decimal(str(need_shares))
        available_cash = Decimal(str(mm_account.cash_balance))
        if available_cash < total_cost and cost_per_share > 0:
            need_shares = int((available_cash / cost_per_share).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            total_sell_qty = min(total_sell_qty, Decimal(str(current_shares)) + Decimal(str(need_shares)))
        if need_shares > 0:
            if mm_holding is None:
                StockHolding.objects.create(
                    funds_account_id=mm_account.id,
                    stock_id=stock.id,
                    shares=round2(total_sell_qty),
                    cost_price=round2(base_price),
                )
            else:
                mm_holding.shares = Decimal(str(mm_holding.shares)) + Decimal(str(need_shares))
                mm_holding.save(update_fields=["shares"])
            actual_cost = round2(Decimal(str(base_price)) * Decimal(str(need_shares)))
            mm_account.cash_balance = Decimal(str(mm_account.cash_balance)) - actual_cost
            mm_account.save(update_fields=["cash_balance"])

    if need_intervene and mm_intensity > 0.3:  # 用户交易不活跃时才干预
        is_up = consecutive_up >= 2
        intervention_price = round2(
            base_price * (1 + (stock_config["regressionPct"] if is_up else -stock_config["regressionPct"]))
        )
        adjusted_intervention_qty = int(round(intervention_qty * mm_intensity))
        if adjusted_intervention_qty > 0:
            orders.append(StockOrder(
                stock_id=stock.id,
                funds_account_id=mm_account.id,
                side="SELL" if is_up else "BUY",
                price=intervention_price,
                quantity=adjusted_intervention_qty,
                amount=round2(intervention_price * adjusted_intervention_qty),
                status="PENDING",
                round=current_round,
            ))

    # 报价中心：按反向动量偏置整体平移（涨 → 下移，跌 → 上移）
    quote_center = round2(Decimal(str(base_price)) * (Decimal("1") - Decimal(str(skew))))
    # 防止 quote_center 极端值
    min_center = round2(base_price * Decimal("0.5"))
    max_center = round2(base_price * Decimal("2.0"))
    quote_center = max(min_center, min(max_center, quote_center))

    # 卖单不超可用持仓：跟踪做市商当前持仓
    mm_holding_refresh = StockHolding.objects.filter(
        funds_account_id=mm_account.id, stock_id=stock.id
    ).first()
    available_shares = Decimal(str(mm_holding_refresh.shares)) if mm_holding_refresh else Decimal("0")

    adjusted_base_quantity = int(round(base_quantity * mm_intensity))

    for i in range(1, levels + 1):
        offset = Decimal(str(spread_eff * i))
        sell_price = round2(quote_center * (Decimal("1") + offset))
        sell_qty = adjusted_base_quantity * i
        sell_amount = round2(sell_price * Decimal(str(sell_qty)))
        buy_price = round2(quote_center * (Decimal("1") - offset))
        if buy_price > 0:
            buy_qty_raw = (Decimal(str(sell_amount)) / Decimal(str(buy_price)))
            buy_qty = (buy_qty_raw * Decimal("1000000")).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / Decimal("1000000")
        else:
            buy_qty = Decimal("0")
        if buy_price > 0 and buy_qty > 0:
            orders.append(StockOrder(
                stock_id=stock.id,
                funds_account_id=mm_account.id,
                side="BUY",
                price=buy_price,
                quantity=buy_qty,
                amount=round2(Decimal(str(buy_price)) * buy_qty),
                status="PENDING",
                round=current_round,
            ))
        actual_sell_qty = min(Decimal(str(sell_qty)), available_shares)
        if actual_sell_qty > 0:
            orders.append(StockOrder(
                stock_id=stock.id,
                funds_account_id=mm_account.id,
                side="SELL",
                price=sell_price,
                quantity=actual_sell_qty,
                amount=round2(sell_price * actual_sell_qty),
                status="PENDING",
                round=current_round,
            ))
            available_shares -= actual_sell_qty

    # 自成交须在建仓之后（确保持仓已补充）
    if self_trade_enabled and not need_intervene and mm_intensity > 0.5:
        base_self_qty = max(1, int(round(base_quantity * self_trade_qty_pct * mm_intensity)))
        self_sell_qty = min(base_self_qty, int(available_shares))
        self_buy_qty = base_self_qty

        if last_change > 1.0:
            direction = -1 if random.random() < 0.7 else 1
        elif last_change < -1.0:
            direction = 1 if random.random() < 0.7 else -1
        else:
            direction = random.choice([-1, 1])

        price_offset_pct = self_trade_pct * min(2.0, abs(last_change) / 5.0 + 0.5)
        price_offset = direction * price_offset_pct

        self_trade_price = round2(Decimal(str(base_price)) * (Decimal("1") + Decimal(str(float(price_offset)))))
        st_buy_price = round2(self_trade_price * (Decimal("1") + Decimal("0.001")))
        st_sell_price = round2(self_trade_price * (Decimal("1") - Decimal("0.001")))

        if self_buy_qty > 0:
            orders.append(StockOrder(
                stock_id=stock.id,
                funds_account_id=mm_account.id,
                side="BUY",
                price=st_buy_price,
                quantity=self_buy_qty,
                amount=round2(st_buy_price * Decimal(str(self_buy_qty))),
                status="PENDING",
                round=current_round,
            ))

        if self_sell_qty > 0:
            orders.append(StockOrder(
                stock_id=stock.id,
                funds_account_id=mm_account.id,
                side="SELL",
                price=st_sell_price,
                quantity=self_sell_qty,
                amount=round2(st_sell_price * Decimal(str(self_sell_qty))),
                status="PENDING",
                round=current_round,
            ))
            available_shares -= Decimal(str(self_sell_qty))

    if orders:
        StockOrder.objects.bulk_create(orders)

        logger.info("[stock] 做市商参数自动生成: stock=%s, spread_pct=%.4f, levels=%s, "
                    "skew_pct=%.4f, depth_pct=%.6f, base_quantity=%s, "
                    "self_trade_pct=%.4f, self_trade_qty_pct=%.4f",
                    stock.code, spread_pct, levels, skew_pct, depth_pct,
                    base_quantity, mm_self_trade_pct, mm_self_trade_qty_pct)

    return len(orders), need_intervene
