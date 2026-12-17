"""股票定价纯函数：撮合价、压力/漂移/理论价、价格计算与 K 线生成、初始价。"""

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

def round2(v) -> Decimal:
    """保留 2 位小数（Decimal 避免 float 累计误差）。

    必须在 localcontext(prec=70) 下 quantize：默认 context 28 位对 10^26 以上会
    InvalidOperation，曾被 except 吞成 0（现金清零事故）。
    """
    if isinstance(v, Decimal):
        d = v
    else:
        try:
            d = Decimal(str(v))
        except (ValueError, ArithmeticError, TypeError):
            return Decimal("0")
    with localcontext() as ctx:
        ctx.prec = 70
        try:
            return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError):
            return Decimal("0")

def clamp(v: float, lo: float, hi: float) -> float:
    """限幅辅助：把 v 截断到 [lo, hi]。"""
    return max(lo, min(hi, v))

def add_fluctuation(value: float, fluctuation_pct: float = 0.2) -> float:
    """给参数添加 ±fluctuation_pct 随机波动（模块级函数，避免每次调用重启定义）。"""
    return value * (1 + random.uniform(-fluctuation_pct, fluctuation_pct))

def candle_noise(seed_a: float, seed_b: float) -> float:
    """确定性伪随机（正弦哈希，可复现）：种子可为 Decimal/float/int，统一转 float。"""
    x = math.sin(float(seed_a) * 127.1 + float(seed_b) * 311.7) * 43758.5453
    return x - math.floor(x)

def compute_match(orders: Iterable[dict]) -> dict:
    """撮合预检：是否可成交 + 参考成交价（最高买与最低卖的中点）。

    注意：此处 tradePrice 只是参考价；逐笔撮合时每对成交价须夹到 [sell.price, buy.price]，
    否则会违反单方限价委托语义（见 advance_one_stock 的撮合循环）。
    """
    orders = list(orders)
    buys = [o for o in orders if o["side"] == "BUY"]
    sells = [o for o in orders if o["side"] == "SELL"]

    highest_buy = max((o["price"] for o in buys), default=0)
    lowest_sell = min((o["price"] for o in sells), default=0)

    total_buy_qty = sum(o["quantity"] for o in buys)
    total_sell_qty = sum(o["quantity"] for o in sells)
    total_buy_amount = sum(o["price"] * o["quantity"] for o in buys)
    total_sell_amount = sum(o["price"] * o["quantity"] for o in sells)

    matched = len(buys) > 0 and len(sells) > 0 and highest_buy >= lowest_sell
    trade_price = (highest_buy + lowest_sell) / 2 if matched else None

    return {
        "highestBuy": highest_buy,
        "lowestSell": lowest_sell,
        "totalBuyQty": total_buy_qty,
        "totalSellQty": total_sell_qty,
        "totalBuyAmount": total_buy_amount,
        "totalSellAmount": total_sell_amount,
        "matched": matched,
        "tradePrice": trade_price,
    }

def compute_pressure(buy_qty: float, sell_qty: float) -> float:
    """净买压力：∈ (-1, 1)，分母 +1 防除零。"""
    denom = buy_qty + sell_qty + 1
    return (buy_qty - sell_qty) / denom

def compute_carbon_drift(
    current_carbon: float,
    industry_avg_carbon: float,
    carbon_saturate_ratio: float = 2,
) -> float:
    """碳排趋势偏置（对数压缩）：碳排=均值→0、R 倍均值→-1、零碳排→+1；均值≤0 无法归一→0。"""
    if industry_avg_carbon <= 0:
        return 0
    if current_carbon <= 0:
        return 1
    r = current_carbon / industry_avg_carbon
    k = math.log(carbon_saturate_ratio if carbon_saturate_ratio > 1 else 2)
    return min(1, -math.log(r) / k)

def compute_drift(
    happiness: float,
    current_carbon: float,
    industry_avg_carbon: float,
    happiness_impact: float,
    carbon_impact: float,
    carbon_saturate_ratio: float = 2,
) -> float:
    """趋势偏置：幸福度/碳排压缩为长期趋势偏置。"""
    h = (happiness - 50) / 50
    c = compute_carbon_drift(current_carbon, industry_avg_carbon, carbon_saturate_ratio)
    return happiness_impact * h + carbon_impact * c

def compute_theoretical(
    last_close: float,
    pressure: float,
    drift: float,
    max_move_pct: float,
) -> float:
    """理论价：上轮收盘 × (1 + 压力×maxMovePct + 偏置×maxMovePct)。"""
    return last_close * (1 + pressure * max_move_pct + drift * max_move_pct)

def compute_price(factors: dict, config: dict) -> dict:
    """最终价：成交价与理论价加权后限幅，保留 2 位小数。"""
    pressure = compute_pressure(factors["buyQty"], factors["sellQty"])
    drift = compute_drift(
        factors["happiness"],
        factors["currentCarbon"],
        factors["industryAvgCarbon"],
        config["happinessImpact"],
        config["carbonImpact"],
        config["carbonSaturateRatio"],
    )
    theoretical = compute_theoretical(
        factors["lastClose"], pressure, drift, config["maxMovePct"]
    )

    # 非对称限幅（防连板）：upper/lowerLimitPct 可分别覆盖涨跌侧，缺省回落 limitPct。
    upper_pct = config.get("upperLimitPct", config["limitPct"])
    lower_pct = config.get("lowerLimitPct", config["limitPct"])
    upper = factors["lastClose"] * (1 + upper_pct)
    lower = factors["lastClose"] * (1 - lower_pct)

    trade_price = factors.get("tradePrice")
    if factors["matched"] and trade_price is not None and math.isfinite(trade_price):
        w = config["tradePriceWeight"]
        blended = w * trade_price + (1 - w) * theoretical
        final = clamp(blended, lower, upper)
        used_trade_price = True
    else:
        final = clamp(factors["lastClose"], lower, upper)
        used_trade_price = False

    final = round2(final)
    return {
        "pressure": pressure,
        "drift": drift,
        "theoretical": theoretical,
        "final": final,
        "usedTradePrice": used_trade_price,
    }

def build_candle(
    open_: float,
    close: float,
    round_: int,
    theoretical: float | None = None,
    limit_pct: float = 0.1,
    upper_pct: float | None = None,
    lower_pct: float | None = None,
    trade_high: float | None = None,
    trade_low: float | None = None,
) -> dict:
    """构建 K 线（内部 float 运算，末尾 round2 到 0.01）。

    trade_high/trade_low 必须喂本轮真实成交价的极值：贴限价的成交会超出
    「body+理论价+噪声」的合成范围，K 线要如实反映（仍夹在限幅内）。
    """
    open_ = float(open_)
    close = float(close)

    up_pct = upper_pct if upper_pct is not None else limit_pct
    dn_pct = lower_pct if lower_pct is not None else limit_pct
    upper = float(round2(Decimal(str(open_)) * (Decimal("1") + Decimal(str(up_pct)))))
    lower = float(round2(Decimal(str(open_)) * (Decimal("1") - Decimal(str(dn_pct)))))
    range_ = upper - lower

    body_high = float(max(open_, close))
    body_low = float(min(open_, close))

    high = body_high
    low = body_low
    if theoretical is not None and math.isfinite(theoretical):
        t = float(min(max(theoretical, lower), upper))
        high = max(high, t)
        low = min(low, t)
    if trade_high is not None and math.isfinite(trade_high):
        high = max(high, float(min(max(trade_high, lower), upper)))
    if trade_low is not None and math.isfinite(trade_low):
        low = min(low, float(min(max(trade_low, lower), upper)))

    # 影线长度：优先真实成交价范围，其次理论价差，最后股价百分比。
    price = float(open_)
    if price > 0:
        if trade_high is not None and trade_low is not None:
            trade_range = float(trade_high) - float(trade_low)
            # 影线基础长度 = 成交价范围的30%~70%（确保影线能覆盖成交价）
            base_wick = trade_range * (0.3 + 0.4 * candle_noise(round_, open_))
        elif theoretical is not None and math.isfinite(theoretical):
            theory_diff = abs(float(theoretical) - close)
            base_wick = theory_diff * (0.5 + 0.5 * candle_noise(round_, open_))
        else:
            change_pct_abs = abs(close - open_) / price if price > 0 else 0
            base_wick_pct = 0.003 + min(0.007, change_pct_abs * 0.3)
            base_wick = price * base_wick_pct

        random_factor_a = 0.6 + 0.8 * candle_noise(round_, open_)
        random_factor_b = 0.6 + 0.8 * candle_noise(round_ * 3 + 7, open_)

        up_wick = base_wick * random_factor_a
        down_wick = base_wick * random_factor_b
    else:
        wick = range_ * 0.05  # 影线取涨跌停区间的 5%
        up_wick = wick * candle_noise(round_, open_)
        down_wick = wick * candle_noise(round_ * 3 + 7, open_)

    high = float(round2(min(upper, high + up_wick)))
    low = float(round2(max(lower, low - down_wick)))

    change_pct = (
        float(
            (Decimal(str(close - open_)) / Decimal(str(open_)) * 100).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
        if open_ != 0
        else 0
    )
    return {
        "round": round_,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "changePct": change_pct,
    }

def compute_init_price(
    init_net_profit: float, total_shares: float, industry_pe: float
) -> float:
    """初始价公式：ROUND(initNetProfit*10000/totalShares/industryPE, 2)。"""
    if industry_pe <= 0 or total_shares <= 0:
        # 非法参数不再静默返回 0：告警便于排查配置错误
        logger.warning(
            "compute_init_price 非法参数 industry_pe=%s total_shares=%s，返回 0",
            industry_pe,
            total_shares,
        )
        return 0
    price = (
        Decimal(str(init_net_profit))
        * 10000
        / Decimal(str(total_shares))
        / Decimal(str(industry_pe))
    )
    return float(price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
