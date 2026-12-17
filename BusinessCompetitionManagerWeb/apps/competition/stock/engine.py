"""股票撮合 / 定价引擎。

纯函数（compute_match/compute_price/build_candle/compute_init_price）；advance_round 是 ORM 编排入口。
撮合=最高买 vs 最低卖，成交价须夹在 [卖价, 买价] 内（全市场中点价会越出单笔限价）；
未成交走平盘/趋势漂移但 round 照常推进，K 线无空洞。

多库：competition_id 仅对外参数，ORM 不按比赛过滤（一个比赛一个库，归属即库归属）；
事务经 comp_atomic() 落比赛库连接；字段值走 field_key 口径（IndustryField pk 解析）；
推送只当信号，轮次末尾广播一次 stock-updated。
"""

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
from .pricing import (  # noqa: F401  (re-export: 兼容既有引用路径)
    add_fluctuation,
    build_candle,
    candle_noise,
    clamp,
    compute_carbon_drift,
    compute_drift,
    compute_init_price,
    compute_match,
    compute_pressure,
    compute_price,
    compute_theoretical,
    round2,
)
from .config import (  # noqa: F401  (re-export: 兼容既有引用路径)
    DEFAULT_STOCK_CONFIG,
    EPS,
    StockError,
    _ANTI_STREAK_CAP_PCT,
    _ANTI_STREAK_FACTOR,
    comp_atomic,
    resolve_stock_config,
)
from .fields import (  # noqa: F401  (re-export: 兼容既有引用路径)
    _MAP_OVERVIEW_SOURCES,
    _average_pe,
    _build_pe_value_map,
    _field_key_cache,
    _field_key_of,
    _finite_positive,
    _load_map_overview,
    _parse_exact_number,
    _parse_field_ref,
    _parse_field_refs,
    _parse_pe_refs,
    apply_pb_round,
    effective_carbon,
    effective_happiness,
    effective_industry_avg_carbon,
    effective_pe,
    random_pe,
    resolve_effective_pbs,
    resolve_field_value_map,
    resolve_field_value_or_default,
)
from .fundamentals import (  # noqa: F401  (re-export: 兼容既有引用路径)
    _recompute_calc_after_cash_write,
    calculate_fundamental_score,
    calculate_raw_fundamental_score,
    calculate_relative_fundamental_score,
    write_field_value_in_tx,
)
from .market_maker import (  # noqa: F401  (re-export: 兼容既有引用路径)
    generate_market_maker_orders,
)

def _advance_round_flat(
    stock, competition_id: int, limit_pct: float,
    drift_data: dict | None = None,
) -> tuple[int, dict]:
    """平盘推进：轮次 +1、生成 K 线、作废旧轮订单（无订单/不成交两种情形共用）。

    保证各股票 round 全局同步、K 线无空洞；调用方须处于 comp_atomic() 内。
    drift_data 提供时按幸福度/碳排计算价格漂移，否则价格不动。
    """
    from .models import Stock, StockCandle, StockOrder
    from decimal import Decimal as D

    new_round = stock.round + 1
    old_price = stock.current_price

    # 无交易也按幸福度/碳排趋势漂移
    if drift_data:
        drift = compute_drift(
            drift_data["happiness"],
            drift_data["currentCarbon"],
            drift_data["industryAvgCarbon"],
            drift_data["happinessImpact"],
            drift_data["carbonImpact"],
            drift_data["carbonSaturateRatio"],
        )
        max_move = drift_data["maxMovePct"]
        # drift 定方向，幅度 ±60% 随机
        trend_drift = drift * (1 + random.uniform(-0.6, 0.6))
        # 基础噪声直接作用于价格（不乘 maxMovePct）：drift≈0 时也有波动
        base_noise_pct = random.uniform(-0.02, 0.02)
        theoretical = float(old_price) * (1 + trend_drift * max_move + base_noise_pct)
        upper = float(old_price) * (1 + limit_pct)
        lower = float(old_price) * (1 - limit_pct)
        new_price = round2(max(lower, min(upper, theoretical)))
        # 价格不为 0
        if new_price < Decimal("0.01"):
            new_price = Decimal("0.01")
    else:
        drift = 0.0
        new_price = old_price

    candle = build_candle(
        float(old_price), float(new_price), new_round, None, limit_pct
    )
    StockCandle.objects.create(
        stock_id=stock.id,
        open=candle["open"],
        high=candle["high"],
        low=candle["low"],
        close=candle["close"],
        change_pct=candle["changePct"],
        round=candle["round"],
    )
    Stock.objects.filter(pk=stock.id).update(
        current_price=new_price, round=new_round, updated_at=timezone.now()
    )
    # 轮次推进后处理旧轮订单：批量更新（避免逐个 save 的性能问题）
    old_orders = StockOrder.objects.filter(
        stock_id=stock.id,
        status="PENDING",
        round__lt=new_round,
    )

    if old_orders.exists():
        current_price = new_price
        upper_limit = current_price * (1 + D(str(limit_pct)))
        lower_limit = current_price * (1 - D(str(limit_pct)))

        cancel_ids = []
        keep_ids = []
        for order in old_orders:
            order_price = D(str(order.price))
            if order_price < lower_limit or order_price > upper_limit:
                cancel_ids.append(order.id)
            else:
                keep_ids.append(order.id)

        # 推送只当信号：轮末统一发，避免逐条广播。
        if cancel_ids:
            StockOrder.objects.filter(id__in=cancel_ids).update(
                status="CANCELLED", updated_at=timezone.now())

        if keep_ids:
            StockOrder.objects.filter(id__in=keep_ids).update(
                round=new_round, updated_at=timezone.now())

    return new_round, candle

def _stock_drift_data(stock, field_map: dict, stock_config: dict) -> dict:
    """无成交时的趋势漂移输入（幸福度/碳排及其权重）。"""
    return {
        "happiness": float(effective_happiness(stock, field_map)),
        "currentCarbon": float(effective_carbon(stock, field_map)),
        "industryAvgCarbon": float(effective_industry_avg_carbon(stock, field_map)),
        "happinessImpact": stock_config["happinessImpact"],
        "carbonImpact": stock_config["carbonImpact"],
        "carbonSaturateRatio": stock_config["carbonSaturateRatio"],
        "maxMovePct": stock_config["maxMovePct"],
    }


def _apply_market_callback(stock, final_price, stock_config: dict):
    """市场自然波动：情绪冲击 + 基于近期 K 线的技术性回调；返回调整后的最终价。"""
    if not stock_config.get("mmCallbackEnabled", True):
        return final_price
    from .models import StockCandle

    recent_candles = list(
        StockCandle.objects.filter(
            stock_id=stock.id,
        ).order_by("-round")[:10]
    )

    if not recent_candles:
        return final_price
    recent_changes = [float(c.change_pct) for c in recent_candles[:5]]
    avg_change = sum(recent_changes) / len(recent_changes)

    # 计算连续涨跌轮数（用局部变量，不覆盖外部传入的 consecutive_up/down）
    candle_consec_up = 0
    candle_consec_down = 0
    for candle in recent_candles:
        if candle.change_pct > 0:
            candle_consec_up += 1
            candle_consec_down = 0
        elif candle.change_pct < 0:
            candle_consec_down += 1
            candle_consec_up = 0
        else:
            break

    # 回调概率 = 基础 3% + 连涨/均涨幅加成
    base_prob = 0.03

    if candle_consec_up >= 4:
        up_factor = min(0.15, (candle_consec_up - 3) * 0.04)
        base_prob += up_factor

    if avg_change > 1.5:
        change_factor = min(0.1, (avg_change - 1.5) * 0.04)
        base_prob += change_factor

    if random.random() < 0.15:
        sentiment = random.choice([-1, 1])
        sentiment_pct = random.uniform(0.008, 0.025)  # 0.8%~2.5%
        final_price = final_price * (1 + Decimal(str(sentiment * sentiment_pct)))
        logger.info(f"[stock] 市场情绪变化: stock={stock.code}, "
                   f"{'上涨' if sentiment > 0 else '下跌'}{sentiment_pct*100:.1f}%")

    if random.random() < base_prob:
        if avg_change > 2.0:  # 提高触发门槛
            callback_pct = random.uniform(0.01, 0.03)  # 1%~3%（降低）
        elif avg_change > 1.5:
            callback_pct = random.uniform(0.008, 0.02)  # 0.8%~2%（降低）
        else:
            callback_pct = random.uniform(0.005, 0.012)  # 0.5%~1.2%（降低）

        final_price = final_price * (1 - Decimal(str(callback_pct)))
        logger.info(f"[stock] 技术性回调: stock={stock.code}, "
                   f"近期平均涨幅{avg_change:.1f}%, 回调{callback_pct*100:.1f}%")
    return final_price


def advance_one_stock(
    stock,
    competition_id: int,
    field_map: dict,
    stock_config: dict,
    consecutive_up: int = 0,
    consecutive_down: int = 0,
    mm_config: dict | None = None,
    last_change: float = 0.0,
    all_stocks: list | None = None,
) -> dict | None:
    """推进单只股票一轮：撮合、定价、写持仓/现金/订单状态、生成 K 线。

    skipped=True 表示平盘轮（无成交，价格不动但 round 照常推进）；
    last_change 为上一根 K 线涨跌%（做市商反向偏置与波动自适应价差输入）。
    """
    from .models import Stock, StockCandle, StockFundsAccount, StockHolding, StockOrder

    with comp_atomic():
        # 本轮用户订单数（非做市商）：越少则做市商干预越强
        user_orders_count = StockOrder.objects.filter(
            stock_id=stock.id,
            round=stock.round,
            status="PENDING",
        ).exclude(funds_account__name="AI做市商").count()

        # 干预强度分档：0 单 1.0 / 1-2 单 0.7 / 3-5 单 0.4 / >5 单 0.1
        if user_orders_count == 0:
            mm_intensity = 1.0
        elif user_orders_count <= 2:
            mm_intensity = 0.7
        elif user_orders_count <= 5:
            mm_intensity = 0.4
        else:
            mm_intensity = 0.1

        mm_config_with_intensity = dict(mm_config or {})
        mm_config_with_intensity["intensity"] = mm_intensity

        # 做市商挂单（建仓/扣款/挂单与撮合同一事务）
        mm_count, mm_intervened = generate_market_maker_orders(
            stock, competition_id, stock_config, mm_config_with_intensity,
            consecutive_up, consecutive_down, last_change, field_map, all_stocks,
        )

        # 含旧轮 PENDING 单：价格仍在范围内的继续参与撮合
        all_orders = list(
            StockOrder.objects.select_related("funds_account").filter(
                stock_id=stock.id,
                status="PENDING",
                round__lte=stock.round,  # 包括当前轮和旧轮
            ).order_by("created_at")
        )

        from decimal import Decimal as D
        current_price = stock.current_price
        upper_limit = current_price * (1 + D(str(stock_config["limitPct"])))
        lower_limit = current_price * (1 - D(str(stock_config["limitPct"])))

        orders = []
        cancel_ids = []
        for order in all_orders:
            if order.round == stock.round:
                orders.append(order)
            else:
                order_price = D(str(order.price))
                if lower_limit <= order_price <= upper_limit:
                    orders.append(order)
                else:
                    cancel_ids.append(order.id)

        if cancel_ids:
            StockOrder.objects.filter(id__in=cancel_ids).update(
                status="CANCELLED", updated_at=timezone.now())
        # 无任何订单（做市商关闭且无委托）→ 按幸福度/碳排趋势漂移，避免长期平盘
        if not orders:
            drift_data = _stock_drift_data(stock, field_map, stock_config)
            new_round, candle = _advance_round_flat(
                stock, competition_id, stock_config["limitPct"], drift_data
            )
            return {
                "stockId": stock.id,
                "code": stock.code,
                "round": new_round,
                "skipped": True,
                "matched": False,
                "finalPrice": float(candle["close"]),
                "pressure": 0.0,
                "drift": drift_data["happiness"] * stock_config["happinessImpact"],
                "theoretical": float(candle["close"]),
                "buyQty": 0,
                "sellQty": 0,
                "buyAmount": 0,
                "sellAmount": 0,
                "candle": candle,
            }

        match = compute_match(
            [{"side": o.side, "price": o.price, "quantity": o.quantity} for o in orders]
        )

        # expand-limit 模式：连续封板 ≥ 2 轮临时放宽限幅；但下方防连板硬约束会把同侧
        # 收紧到 9.6%，实际只在刻意配置更高封板判定时才有差异，保留兼容
        limit_pct = stock_config["limitPct"]
        if stock_config["interventionMode"] == "expand-limit":
            consec = max(consecutive_up, consecutive_down)
            if consec >= 2:
                limit_pct = min(0.2, stock_config["limitPct"] * (1 + 0.5 * (consec - 1)))
        cfg = dict(stock_config)
        cfg["limitPct"] = limit_pct

        # 防连板硬约束：上轮封板则本轮同侧限幅收紧到 min(96%, 9.6%)，单轮变动恒 < 9.9% 判板线——
        # 任意挂单/任意 limitPct 下连板都不可能（两侧各自生效）。
        upper_pct = limit_pct
        lower_pct = limit_pct
        if consecutive_up >= 1:
            upper_pct = min(limit_pct * _ANTI_STREAK_FACTOR, _ANTI_STREAK_CAP_PCT)
        if consecutive_down >= 1:
            lower_pct = min(limit_pct * _ANTI_STREAK_FACTOR, _ANTI_STREAK_CAP_PCT)
        cfg["upperLimitPct"] = upper_pct
        cfg["lowerLimitPct"] = lower_pct

        # 数值入口统一转 float（compute_* 走 float），final 再转 Decimal 走 Decimal 化路径
        last_close_dec = Decimal(str(stock.current_price))
        factors_dec = {
            "lastClose": float(last_close_dec),
            "buyQty": float(match["totalBuyQty"]),
            "sellQty": float(match["totalSellQty"]),
            "matched": match["matched"],
            "tradePrice": (
                float(match["tradePrice"]) if match.get("tradePrice") is not None else None
            ),
            "happiness": float(effective_happiness(stock, field_map)),
            "currentCarbon": float(effective_carbon(stock, field_map)),
            "industryAvgCarbon": float(effective_industry_avg_carbon(stock, field_map)),
        }
        price = compute_price(factors_dec, cfg)

        # 市场自然波动：模拟真实市场的随机性与趋势性
        final_price = _apply_market_callback(stock, price["final"], stock_config)

        # 波动后强制夹回涨跌停：须用非对称限幅，否则可绕过防连板约束
        upper_bound = last_close_dec * (Decimal("1") + Decimal(str(cfg.get("upperLimitPct", limit_pct))))
        lower_bound = last_close_dec * (Decimal("1") - Decimal(str(cfg.get("lowerLimitPct", limit_pct))))
        final_price = max(lower_bound, min(upper_bound, final_price))

        # final 转 Decimal，供后续 candle 入库/K 线保存等 Decimal 化路径
        price["final"] = final_price

        # 撮合不成交 → 同样走趋势漂移并推进轮次，避免长期平盘、K 线留空洞
        if not match["matched"]:
            drift_data = _stock_drift_data(stock, field_map, stock_config)
            new_round, candle = _advance_round_flat(stock, competition_id, limit_pct, drift_data)
            return {
                "stockId": stock.id,
                "code": stock.code,
                "round": new_round,
                "skipped": True,
                "matched": False,
                "finalPrice": float(candle["close"]),
                "pressure": price["pressure"],
                "drift": price["drift"],
                "theoretical": price["theoretical"],
                "buyQty": match["totalBuyQty"],
                "sellQty": match["totalSellQty"],
                "buyAmount": match["totalBuyAmount"],
                "sellAmount": match["totalSellAmount"],
                "candle": candle,
            }

        # 账户现金 / 持仓运行时快照（统一 Decimal，规避 float 累计误差）
        cash_map: dict[int, Decimal] = {}
        account_objs: dict[int, StockFundsAccount] = {}
        for o in orders:
            if o.funds_account_id not in cash_map:
                acc = o.funds_account
                account_objs[o.funds_account_id] = acc
                if acc.bind_field_id and acc.company_id:
                    v = resolve_field_value_or_default(acc.company_id, acc.bind_field_id)
                    cash_map[o.funds_account_id] = (
                        Decimal(str(v)) if v is not None else Decimal(str(acc.cash_balance))
                    )
                else:
                    cash_map[o.funds_account_id] = Decimal(str(acc.cash_balance))

        account_ids = list(cash_map.keys())
        holding_map: dict[int, dict] = {}
        for h in StockHolding.objects.filter(stock_id=stock.id, funds_account_id__in=account_ids):
            holding_map[h.funds_account_id] = {
                "shares": Decimal(str(h.shares)),
                "costPrice": Decimal(str(h.cost_price)),
            }
        touched_accounts: set[int] = set()

        # 价格-时间优先撮合
        buys = sorted(
            [o for o in orders if o.side == "BUY"],
            key=lambda o: (-o.price, o.created_at),
        )
        sells = sorted(
            [o for o in orders if o.side == "SELL"],
            key=lambda o: (o.price, o.created_at),
        )
        buy_rem: dict[int, Decimal] = {o.id: Decimal(str(o.quantity)) for o in buys}
        sell_rem: dict[int, Decimal] = {o.id: Decimal(str(o.quantity)) for o in sells}
        filled: dict[int, Decimal] = {}
        trade_price = Decimal(str(match["tradePrice"])) if match.get("tradePrice") is not None else None

        bi = 0
        si = 0
        trade_prices: list[Decimal] = []
        while bi < len(buys) and si < len(sells):
            buy = buys[bi]
            sell = sells[si]
            if buy.price < sell.price:
                break
            qty = min(buy_rem[buy.id], sell_rem[sell.id])
            # 统一中点价 tradePrice 可能越出单笔限价（买挂 9.2、卖挂 9 → 中点 9.5 会让买方
            # 高于自己限价买入），故逐对成交价夹到 [卖价, 买价]（已保证 sell.price <= buy.price）。
            pair_price = min(
                max(trade_price, Decimal(str(sell.price))),
                Decimal(str(buy.price)),
            )
            buy_cash = cash_map[buy.funds_account_id]
            if qty * pair_price > buy_cash + EPS:
                qty = buy_cash / pair_price
                if qty <= EPS:
                    buy_rem[buy.id] = Decimal("0")
                    bi += 1
                    continue
            sell_hold = holding_map.get(sell.funds_account_id)
            sell_shares = sell_hold["shares"] if sell_hold else Decimal("0")
            if qty > sell_shares + EPS:
                qty = sell_shares
                if qty <= EPS:
                    sell_rem[sell.id] = Decimal("0")
                    si += 1
                    continue
            # 6 位小数微调（保留买卖双方分摊精度，不入账）
            qty = (qty * Decimal("1000000")).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / Decimal("1000000")
            trade_prices.append(pair_price)

            cash_map[buy.funds_account_id] = cash_map[buy.funds_account_id] - qty * pair_price
            bh = holding_map.get(buy.funds_account_id, {"shares": Decimal("0"), "costPrice": Decimal("0")})
            new_shares = bh["shares"] + qty
            new_cost = (
                (bh["shares"] * bh["costPrice"] + qty * pair_price) / new_shares
                if new_shares > 0
                else pair_price
            )
            holding_map[buy.funds_account_id] = {"shares": new_shares, "costPrice": new_cost}
            cash_map[sell.funds_account_id] = cash_map[sell.funds_account_id] + qty * pair_price
            sh = holding_map.get(sell.funds_account_id, {"shares": Decimal("0"), "costPrice": Decimal("0")})
            holding_map[sell.funds_account_id] = {
                "shares": max(Decimal("0"), sh["shares"] - qty),
                "costPrice": sh["costPrice"],
            }

            touched_accounts.add(buy.funds_account_id)
            touched_accounts.add(sell.funds_account_id)
            filled[buy.id] = filled.get(buy.id, Decimal("0")) + qty
            filled[sell.id] = filled.get(sell.id, Decimal("0")) + qty

            buy_rem[buy.id] = buy_rem[buy.id] - qty
            sell_rem[sell.id] = sell_rem[sell.id] - qty
            if buy_rem[buy.id] <= EPS:
                bi += 1
            if sell_rem[sell.id] <= EPS:
                si += 1

        candle = build_candle(
            stock.current_price, price["final"], stock.round + 1,
            price["theoretical"], cfg["limitPct"], upper_pct, lower_pct,
            trade_high=float(max(trade_prices)) if trade_prices else None,
            trade_low=float(min(trade_prices)) if trade_prices else None,
        )
        new_round = stock.round + 1

        # 现金：绑定字段的账户写字段值，否则写账户余额。
        # touched_field_companies 为本次写了绑定字段的公司，结算后需重算引用它的计算字段。
        touched_field_companies: set[int] = set()
        for acc_id, cash in cash_map.items():
            acc = account_objs.get(acc_id)
            rounded_cash = round2(cash)
            if acc is not None and acc.bind_field_id and acc.company_id:
                write_field_value_in_tx(acc.company_id, acc.bind_field_id, str(rounded_cash))
                touched_field_companies.add(acc.company_id)
            # 同步账户余额列：绑定字段账户列表展示依赖 cash_balance，否则会显示陈旧值
            if acc is not None:
                StockFundsAccount.objects.filter(pk=acc_id).update(
                    cash_balance=rounded_cash, updated_at=timezone.now())
        if touched_field_companies:
            # 现金常被计算字段引用（如「总资产 = 现金 + 持仓市值」），不重算会一直停在旧值；
            # 推送只当信号，轮末统一广播。
            _recompute_calc_after_cash_write(touched_field_companies)

        for acc_id in touched_accounts:
            h = holding_map.get(acc_id)
            if h is None:
                continue
            if h["shares"] > EPS:
                StockHolding.objects.update_or_create(
                    funds_account_id=acc_id,
                    stock_id=stock.id,
                    defaults={
                        "shares": round2(h["shares"]),
                        "cost_price": round2(h["costPrice"]),
                    },
                )
            else:
                # 不清行：delta 用 updated_at 拉变更，删除没有墓碑；保留 0 股让客户端收敛
                StockHolding.objects.update_or_create(
                    funds_account_id=acc_id,
                    stock_id=stock.id,
                    defaults={"shares": Decimal("0"), "cost_price": Decimal("0")},
                )

        for o in orders:
            f = filled.get(o.id, Decimal("0"))
            if f > EPS:
                remaining = Decimal(str(o.quantity)) - f
                if remaining <= EPS:
                    # status 条件兜底：撤单若在本事务读取后落库，不允许被覆盖成已成交
                    StockOrder.objects.filter(pk=o.id, status="PENDING").update(
                        status="FILLED", updated_at=timezone.now())
                else:
                    StockOrder.objects.filter(pk=o.id, status="PENDING").update(
                        quantity=round2(remaining),
                        amount=round2(Decimal(str(o.price)) * remaining),
                        updated_at=timezone.now(),
                    )

        # K 线字段为 snake_case（build_candle 返回驼峰）；成交量取买单侧合计（买卖配对）
        total_volume = Decimal("0")
        for buy_order in buys:
            total_volume += filled.get(buy_order.id, Decimal("0"))

        StockCandle.objects.create(
            stock_id=stock.id,
            open=candle["open"],
            high=candle["high"],
            low=candle["low"],
            close=candle["close"],
            change_pct=candle["changePct"],
            round=candle["round"],
            volume=round2(total_volume),
        )
        Stock.objects.filter(pk=stock.id).update(
            current_price=price["final"], round=new_round, updated_at=timezone.now())

        # 旧轮订单不直接撤销：价格仍在新限幅内的保持有效并升级轮次，避免跨轮以过时
        # 价限成交（下单时的 ±10% 限制随轮次失效）。
        from decimal import Decimal as D

        old_orders = StockOrder.objects.filter(
            stock_id=stock.id,
            status="PENDING",
            round__lt=new_round,
        )

        if old_orders.exists():
            current_price = price["final"]
            upper_limit = current_price * (1 + D(str(cfg["upperLimitPct"])))
            lower_limit = current_price * (1 - D(str(cfg["lowerLimitPct"])))

            cancelled_count = 0
            for order in old_orders:
                order_price = D(str(order.price))
                if order_price < lower_limit or order_price > upper_limit:
                    order.status = "CANCELLED"
                    order.save(update_fields=["status"])
                    cancelled_count += 1
                else:
                    order.round = new_round
                    order.save(update_fields=["round"])

        return {
            "stockId": stock.id,
            "code": stock.code,
            "round": new_round,
            "skipped": False,
            "matched": match["matched"],
            "tradePrice": trade_price,
            "finalPrice": price["final"],
            "theoretical": price["theoretical"],
            "pressure": price["pressure"],
            "drift": price["drift"],
            "usedTradePrice": price["usedTradePrice"],
            "buyQty": match["totalBuyQty"],
            "sellQty": match["totalSellQty"],
            "buyAmount": match["totalBuyAmount"],
            "sellAmount": match["totalSellAmount"],
            "mmIntervened": mm_intervened,
            "mmOrderCount": mm_count,
            "candle": candle,
        }

_advance_locks: dict[int, threading.Lock] = {}

_advance_locks_guard = threading.Lock()
_ADVANCE_LOCKS_MAX = 512

def _try_acquire_advance_lock(competition_id: int) -> bool:
    """进程内快速失败锁；真正的跨 worker 互斥由事务级 advisory lock 兜底。"""
    with _advance_locks_guard:
        lock = _advance_locks.get(competition_id)
        if lock is None:
            if len(_advance_locks) >= _ADVANCE_LOCKS_MAX:
                # 仅清理未持有的历史条目，防止字典随比赛数无限增长；
                # 真正的互斥由事务级 advisory lock 保底。
                for stale_id in [cid for cid, lk in _advance_locks.items() if not lk.locked()]:
                    del _advance_locks[stale_id]
                    if len(_advance_locks) < _ADVANCE_LOCKS_MAX:
                        break
            lock = threading.Lock()
            _advance_locks[competition_id] = lock
        return lock.acquire(blocking=False)

def _release_advance_lock(competition_id: int) -> None:
    """释放推进锁（只释放一次：重复 release 会误释放他人刚获取的锁）。"""
    with _advance_locks_guard:
        lock = _advance_locks.get(competition_id)
        if lock is not None:
            try:
                lock.release()
            except RuntimeError:
                pass

def _try_acquire_advance_xact_lock(competition_id: int) -> bool:
    """事务级 PostgreSQL 咨询锁：跨 worker 互斥，事务结束自动释放。

    必须在使用比赛库连接的 ``comp_atomic()`` 事务内调用。用 xact 锁而不是 session 锁，
    是为了兼容 PgBouncer transaction pooling（会话级锁会被连接复用打乱）。
    """
    alias = get_competition_alias() or 'default'
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(%s), %s)",
            ['stock_advance', int(competition_id)],
        )
        row = cursor.fetchone()
    return bool(row and row[0])

def load_stock_config(competition_id: int) -> dict:
    """解析比赛级 stockConfig（全局库 Competition.stock_config），缺失回退默认值。"""
    from apps.global_.competitions.models import Competition

    comp = Competition.objects.filter(pk=competition_id).first() if competition_id else None
    raw = getattr(comp, "stock_config", None) if comp else None
    return resolve_stock_config(raw if isinstance(raw, dict) else None)

def advance_round(
    competition_id: int,
    stock_ids: list[int] | None = None,
    market_maker: dict | None = None,
    stock_config: dict | None = None,
    operator=None,
    expected_round: int | None = None,
) -> dict:
    """推进一轮：对比赛内（或指定）股票逐只撮合、定价、生成 K 线。

    撮合→定价→K线→做市商→推进 round 全在单事务内，异常整体回滚不落半账；
    比赛库 alias 由 thread-local get_competition_alias() 提供，事务经 comp_atomic 落库。
    ``expected_round`` 非空时校验所有目标股票仍在该轮次，避免并发点击重复推进。
    """
    from .models import Stock, StockCandle

    if not _try_acquire_advance_lock(competition_id):
        raise StockError(
            "轮次推进正在进行中，请稍候", code=409, status_code=409
        )
    try:
        results: list = []

        base_config = load_stock_config(competition_id)
        if stock_config:
            cfg = dict(base_config)
            cfg.update(stock_config)
        else:
            cfg = base_config
        mm_config = market_maker

        total_mm_orders = 0

        # 整轮一个事务：要么全部成功要么整体回滚，避免半场崩溃的脏写；
        # 事务内对 Stock 行加 select_for_update，与跨进程咨询锁形成双重防护。
        with comp_atomic():
            if not _try_acquire_advance_xact_lock(competition_id):
                raise StockError(
                    "轮次推进正在进行中，请稍候", code=409, status_code=409
                )
            qs = Stock.objects.all()
            if stock_ids:
                qs = qs.filter(pk__in=stock_ids)
            if connection.vendor != "sqlite":
                qs = qs.select_for_update()
            stocks = list(qs.order_by("code"))
            if expected_round is not None:
                # 市场轮次是「所有股票的最大轮次」；允许新发行的股票轮次落后，
                # 不能用“每只股票都等于 expectedRound”来判定，否则混合轮次市场永远推进不了。
                from django.db.models import Max

                current_round = Stock.objects.aggregate(m=Max('round'))['m'] or 0
                if int(current_round) != int(expected_round):
                    raise StockError(
                        f"行情已推进到第 {current_round} 轮，请刷新后重试",
                        code=409, status_code=409,
                    )
            field_map = resolve_field_value_map(competition_id)
            # 一次性批量计算每只股票的有效 PE（多选字段平均），避免推进轮次时逐股查库
            pe_map = resolve_effective_pbs(stocks)

            # 批量获取每只股票的最近K线（避免 N+1 查询）
            stock_ids_list = [s.id for s in stocks]
            recent_candles_map: dict[int, list] = {sid: [] for sid in stock_ids_list}
            if stock_ids_list:
                recent_candles = list(
                    StockCandle.objects.filter(
                        stock_id__in=stock_ids_list,
                    ).order_by("stock_id", "-round")
                )
                for candle in recent_candles:
                    if len(recent_candles_map[candle.stock_id]) < 3:
                        recent_candles_map[candle.stock_id].append(candle)

            for stock in stocks:
                apply_pb_round(stock, pe_map)
                recent = recent_candles_map.get(stock.id, [])
                up = 0
                down = 0
                for c in recent:
                    if c.change_pct >= 9.9:
                        up += 1
                        down = 0
                    elif c.change_pct <= -9.9:
                        down += 1
                        up = 0
                    else:
                        break
                r = advance_one_stock(
                    stock, competition_id, field_map, cfg, up, down, mm_config,
                    float(recent[0].change_pct) if recent else 0.0, stocks,
                )
                if r:
                    results.append(r)
                    total_mm_orders += r.get("mmOrderCount", 0)

        advanced = sum(1 for x in results if not x.get("skipped"))

        # 审计留痕：写比赛内审计服务。
        try:
            from apps.competition.audit import services as audit_services

            audit_services.log_action(
                'STOCK_ADVANCE_ROUND',
                actor=operator,
                target=str(competition_id),
                payload={
                    "advanced": advanced,
                    "skipped": len(results) - advanced,
                    "marketMakerOrders": total_mm_orders,
                },
            )
        except Exception:
            logger.warning("[stock] advance_round 审计写入失败", exc_info=True)

        # 推送信号：轮次推进后广播 {type:'stock-updated'}，只当信号不带数据
        new_round = max((x.get("round") or 0 for x in results), default=0)
        try:
            from .services import broadcast_stock_updated

            broadcast_stock_updated(competition_id, new_round)
        except Exception:
            logger.warning("[stock] advance_round 广播失败", exc_info=True)

        return {
            "advanced": advanced,
            "skipped": len(results) - advanced,
            "results": results,
            "marketMakerOrders": total_mm_orders,
        }
    finally:
        _release_advance_lock(competition_id)
