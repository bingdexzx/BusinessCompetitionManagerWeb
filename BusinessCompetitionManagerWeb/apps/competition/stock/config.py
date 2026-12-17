"""股票配置与基础定义：常数、StockError、默认配置与配置合并。"""

from __future__ import annotations

import importlib
import json
import logging
import math
import random
import threading
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation, localcontext
from types import MappingProxyType
from typing import Iterable
from django.db import connection, connections, transaction
from django.utils import timezone
from apps.common.context import get_competition_alias

EPS = Decimal("1e-9")

class StockError(Exception):
    """股票业务错误：code/status 供视图层统一包装。"""

    def __init__(self, message, code=400, status_code=None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code or code

def comp_atomic():
    """比赛库事务：多库下事务必须落比赛库连接。"""
    return transaction.atomic(using=(get_competition_alias() or 'default'))

DEFAULT_STOCK_CONFIG = MappingProxyType({
    "limitPct": 0.1,
    "maxMovePct": 0.08,
    "happinessImpact": 0.3,
    "carbonImpact": 0.3,
    "mmDepthPct": 0.0005,
    "mmMinQty": 500,
    "mmMaxQty": 50000,
    "mmSpreadPct": 0.02,
    "mmSkewPct": 0.02,
    "interventionMode": "regression",
    "regressionPct": 0.02,
    "tradePriceWeight": 0.7,
    "carbonSaturateRatio": 2,
    # 做市商自成交配置
    "mmSelfTradeEnabled": True,
    "mmSelfTradePct": 0.005,
    "mmSelfTradeQtyPct": 0.05,
    # 做市商随机事件配置
    "mmBadNewsProb": 0.05,
    "mmGoodNewsProb": 0.04,
    "mmBadNewsImpact": 0.08,
    "mmGoodNewsImpact": 0.06,
    # 估值回归配置
    "mmRegressionThreshold": 0.3,
    "mmRegressionStrength": 0.2,
    # 市场自然波动配置
    "mmCallbackEnabled": True,
})

# 防连板因子：上轮封板时本轮同侧限幅收紧。默认 10%×0.96=9.6% < 9.9%（封板判定线）。
_ANTI_STREAK_FACTOR = 0.96

# 绝对上限与判板线挂钩：limitPct 大时 96% 收缩仍可能 ≥9.9%（15%×0.96=14.4%），
# 故同侧取 min(limitPct×0.96, 9.6%)，任意配置下连板都不可能。
_ANTI_STREAK_CAP_PCT = 0.096

def resolve_stock_config(input_: dict | None) -> dict:
    """将未知/缺失字段合并回默认值，保证运行期类型完整。"""
    if not input_ or not isinstance(input_, dict):
        return dict(DEFAULT_STOCK_CONFIG)
    merged = dict(DEFAULT_STOCK_CONFIG)
    merged.update(input_)
    return merged
