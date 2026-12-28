"""股票基本面评分与事务内字段写：原始/相对基本面得分、结算字段写入与重算。"""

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
    clamp,
)
from .config import (
    StockError,
    comp_atomic,
)
from .fields import (
    _field_key_of,
)

def write_field_value_in_tx(
    company_id: int, industry_field_id: int, value: str
) -> None:
    """事务内写入单个字段值（version 乐观锁 + 冲突重试一次）。"""
    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.industries.models import CompanyFieldValue, IndustryField

    field_key = _field_key_of(industry_field_id)
    if not field_key:
        logger.warning(
            "[stock] write_field_value_in_tx 字段不存在 industry_field_id=%s", industry_field_id,
        )
        return
    try:
        field = IndustryField.objects.get(pk=industry_field_id)
    except IndustryField.DoesNotExist:
        logger.warning(
            "[stock] write_field_value_in_tx 字段不存在 industry_field_id=%s", industry_field_id,
        )
        return
    fiscal_year = None
    if field.data_table == IndustryField.DataTable.FINANCE:
        from apps.competition.fiscal.services import current_open_fiscal_year

        fiscal_year = current_open_fiscal_year()
    # 冻结守卫：公司有合同处于修改流程时，股票结算也不许改字段（与手工修改同口径）
    from apps.competition.contracts.engine import ContractError, assert_field_writable

    try:
        assert_field_writable(company_id, field_key)
    except ContractError as exc:
        raise StockError(str(exc)) from exc

    def _lookup():
        return CompanyFieldValue.objects.filter(
            company_id=company_id, field_key=field_key, fiscal_year=fiscal_year
        ).first()

    fv = _lookup()
    before = fv.value if fv is not None else None
    if fv is None:
        CompanyFieldValue.objects.create(
            company_id=company_id,
            field_key=field_key,
            fiscal_year=fiscal_year,
            value=value,
            version=1,
        )
    else:
        # 乐观锁：WHERE 含 version，避免并发写入被静默覆盖、version 写歪导致后续编辑永久 409。
        updated = CompanyFieldValue.objects.filter(
            pk=fv.pk, version=fv.version
        ).update(value=value, version=fv.version + 1, updated_at=timezone.now())
        if not updated:
            # 版本冲突：重读最新版本后重试一次（并发写入优先）。
            fv = _lookup()
            if fv is not None:
                before = fv.value
                updated = CompanyFieldValue.objects.filter(
                    pk=fv.pk, version=fv.version
                ).update(value=value, version=fv.version + 1, updated_at=timezone.now())
            if not updated:
                # 极端情况下仍冲突：记录告警并跳过本次写入，避免静默覆盖也不阻断整轮推进
                logger.warning(
                    "[stock] write_field_value_in_tx 乐观锁冲突重试失败 company=%s field=%s",
                    company_id, field_key,
                )
                return
    if before is None or str(before) != str(value):
        FieldLog.objects.create(
            company_id=company_id, field_key=field_key,
            data_table=field.data_table,
            event=FieldLog.Event.VALUE_CHANGE, op='SET',
            before_raw=before, after_raw=value,
            source=FieldLog.Source.STOCK,
        )
        from apps.competition.fieldlogs.models import FieldChange
        from apps.competition.fieldlogs.services import record_field_change

        record_field_change(
            target=FieldChange.Target.COMPANY,
            company_id=company_id,
            field_key=field_key, fiscal_year=fiscal_year,
            op='SET', value=value, before=before, after=value,
            source=FieldLog.Source.STOCK,
            role=FieldChange.Role.OTHER,
        )

def _recompute_calc_after_cash_write(company_ids) -> None:
    """结算写入绑定字段后重算这些公司的计算字段（失败不拖垮整轮结算）。

    必须逐家公司套独立保存点：重算异常后若不加保存点，当前事务已被标记「需回滚」，
    后续任何查询都会抛 TransactionManagementError。
    """
    from apps.competition.companies.models import Company
    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.industries.services import recompute_company_fields

    fiscal_year = current_open_fiscal_year()
    for cid in company_ids:
        try:
            company = Company.objects.filter(pk=cid).first()
            if company is None:
                continue
            with comp_atomic():
                recompute_company_fields(
                    company, fiscal_year=fiscal_year,
                    log_source=FieldLog.Source.CALC)
        except Exception as exc:
            logger.warning(
                "[stock] 结算后重算公司 #%s 计算字段失败：%s", cid, exc
            )
    if company_ids:
        from apps.common.broadcast import emit_resource_changed_after_commit
        from apps.common.context import get_competition_id

        emit_resource_changed_after_commit(
            get_competition_id(), 'companies', 'updated', {'reason': 'stock'})

def calculate_raw_fundamental_score(stock) -> float:
    """原始基本面评分（0-100，越高越好），用于相对排名：PE/碳排/幸福度/股本四因子。"""
    score = 50.0

    pe = getattr(stock, 'industry_pe', None)
    if pe and pe > 0:
        pe_float = float(pe)
        if pe_float <= 10:
            score += 20
        elif pe_float <= 15:
            score += 10
        elif pe_float <= 20:
            score += 0
        else:
            score -= 10

    carbon = getattr(stock, 'current_carbon', None)
    avg_carbon = getattr(stock, 'industry_avg_carbon', None)
    if carbon is not None and avg_carbon and avg_carbon > 0:
        carbon_float = float(carbon)
        avg_carbon_float = float(avg_carbon)
        carbon_ratio = carbon_float / avg_carbon_float
        if carbon_ratio < 0.7:
            score += 15
        elif carbon_ratio < 0.9:
            score += 5
        elif carbon_ratio > 1.3:
            score -= 15
        elif carbon_ratio > 1.1:
            score -= 5

    happiness = getattr(stock, 'happiness', None)
    if happiness is not None:
        happiness_float = float(happiness)
        if happiness_float >= 80:
            score += 15
        elif happiness_float >= 60:
            score += 5
        elif happiness_float < 40:
            score -= 10

    total_shares = getattr(stock, 'total_shares', None)
    if total_shares and total_shares > 0:
        shares_billion = float(total_shares) / 10000
        if 2 <= shares_billion <= 8:
            score += 10
        elif shares_billion < 1:
            score -= 5
        elif shares_billion > 15:
            score -= 5

    return clamp(score, 0, 100)

def calculate_relative_fundamental_score(stock, all_stocks: list) -> float:
    """基于相对排名的基本面评分（-0.5~0.5）：横向比较避免同涨同跌，仅前 30% 得正分。"""
    if not all_stocks or len(all_stocks) <= 2:
        raw_score = calculate_raw_fundamental_score(stock)
        return clamp((raw_score - 50) / 100.0, -0.3, 0.3)

    raw_scores = []
    for s in all_stocks:
        raw_scores.append(calculate_raw_fundamental_score(s))

    current_score = calculate_raw_fundamental_score(stock)
    rank = sum(1 for s in raw_scores if s < current_score)
    # (rank + 0.5) / len：避免所有股票基本面相同时全部得最低分
    percentile = (rank + 0.5) / len(raw_scores)

    if percentile >= 0.7:
        score = (percentile - 0.7) * 1.67
    elif percentile <= 0.3:
        score = (percentile - 0.3) * 1.67
    else:
        score = 0.0

    random_factor = random.uniform(-0.1, 0.1)
    score += random_factor

    return clamp(score, -0.5, 0.5)

def calculate_fundamental_score(stock, all_stocks: list | None = None) -> float:
    """基本面评分：≤2 只股票用绝对评分（避免极端分化），否则用相对排名（实现市场分化）。"""
    if not all_stocks or len(all_stocks) <= 2:
        raw_score = calculate_raw_fundamental_score(stock)
        # 0-100 → -0.3~0.3，缩小范围避免极端
        return clamp((raw_score - 50) / 100.0, -0.3, 0.3)
    else:
        return calculate_relative_fundamental_score(stock, all_stocks)
