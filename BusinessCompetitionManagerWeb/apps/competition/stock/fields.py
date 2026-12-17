"""股票字段解析：产业字段/PB/PE 引用解析、有效值与默认值解析、字段键缓存。"""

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
    compute_init_price,
)

def _parse_exact_number(text) -> "int | Decimal | None":
    """数字字符串 → int（任意精度）或 Decimal；解析失败 None。

    绝不 float 化：double 在 2^53 以上丢精度，且 JSON 出站变 2e+30 科学计数，
    前端正则不识别导致「大数不展示」。
    """
    s = str(text).strip() if text is not None else ""
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None

_field_key_cache: dict[tuple[str, int], "str | None"] = {}
_FIELD_KEY_CACHE_MAX = 4096

def _field_key_of(industry_field_id) -> "str | None":
    """产业字段 ID（IndustryField pk，PE 绑定 / 账户绑定口径）→ field_key。

    CompanyFieldValue 按 (company, field_key, fiscal_year) 存取，不是 (company_id, industry_field_id)。
    """
    try:
        fid = int(industry_field_id)
    except (TypeError, ValueError):
        return None
    cache_key = (get_competition_alias() or 'default', fid)
    if cache_key in _field_key_cache:
        return _field_key_cache[cache_key]
    from apps.competition.industries.models import IndustryField

    key = IndustryField.objects.filter(pk=fid).values_list("field_key", flat=True).first()
    if len(_field_key_cache) >= _FIELD_KEY_CACHE_MAX:
        _field_key_cache.clear()
    _field_key_cache[cache_key] = key
    return key

def resolve_field_value_or_default(
    company_id: int, industry_field_id: int
) -> "int | Decimal | None":
    """读取公司产业字段当前值，无记录回退 IndustryField.default_value。

    返回 int|Decimal|None（不 float 化）；调用方与 float 混算会 TypeError，需 Decimal(str(v))。
    """
    from apps.competition.industries.models import CompanyFieldValue, IndustryField

    field_key = _field_key_of(industry_field_id)
    if not field_key:
        return None
    try:
        field = IndustryField.objects.get(pk=industry_field_id)
    except IndustryField.DoesNotExist:
        return None
    fiscal_year = None
    if field.data_table == IndustryField.DataTable.FINANCE:
        from apps.competition.fiscal.services import current_open_fiscal_year

        fiscal_year = current_open_fiscal_year()
    if fiscal_year is not None:
        fv = CompanyFieldValue.objects.filter(
            company_id=company_id, field_key=field_key, fiscal_year=fiscal_year
        ).first()
    else:
        fv = None
    if fv is None or fv.value is None:
        # 财报字段尚未写当前财年行时，兼容历史/初始的无财年值。
        fv = CompanyFieldValue.objects.filter(
            company_id=company_id, field_key=field_key, fiscal_year__isnull=True
        ).first()
    if fv is not None and fv.value is not None:
        n = _parse_exact_number(fv.value)
        if n is not None:
            return n
    if field.default_value is not None:
        n = _parse_exact_number(field.default_value)
        if n is not None:
            return n
    return None

# 区域总览数据源候选：MapRegion 已改为 MapNode/MapEdge，区域总览卡片不存在时 cards 为空；
# 找不到入口回退空映射（effective_* 随即回落 stock 静态值）。
_MAP_OVERVIEW_SOURCES = (
    "apps.competition.regions.services.map_overview",
    "apps.competition.basedata.services.get_map_overview",
    "apps.competition.basedata.views.get_map_overview",
)

def _load_map_overview(competition_id: int) -> list:
    """解析区域总览数据源（可插拔），不可用返回 []。"""
    for dotted in _MAP_OVERVIEW_SOURCES:
        module_path, _, name = dotted.rpartition(".")
        try:
            fn = getattr(importlib.import_module(module_path), name, None)
        except Exception:
            logger.debug("区域总览数据源导入失败 %s", dotted, exc_info=True)
            continue
        if callable(fn):
            try:
                return fn(competition_id) or []
            except Exception:
                logger.warning("resolve_field_value_map 数据源失败 %s", dotted, exc_info=True)
                return []
    return []

def resolve_field_value_map(competition_id: int) -> dict[str, float | None]:
    """构建「区域:卡片 → 实时值」映射，供股票绑定字段实时引用（数据源见 _MAP_OVERVIEW_SOURCES）。"""
    field_map: dict[str, float | None] = {}
    if not competition_id:
        return field_map
    try:
        overview = _load_map_overview(competition_id)
    except Exception:
        logger.warning("resolve_field_value_map 失败 comp=%s", competition_id, exc_info=True)
        return field_map
    for r in overview:
        for card in r.get("cards", []):
            key = f"{r.get('region')}:{card.get('id')}"
            val: float | None = None
            if card.get("valid") and card.get("value") is not None:
                try:
                    n = float(card["value"])
                    val = n if math.isfinite(n) else None
                except (ValueError, TypeError):
                    val = None
            field_map[key] = val
    return field_map

def _parse_field_ref(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        v = json.loads(raw)
        region = v.get("region") if isinstance(v, dict) else None
        card_id = v.get("cardId") if isinstance(v, dict) else None
        if isinstance(region, str) and (isinstance(card_id, str) or isinstance(card_id, int)):
            return {"region": region, "cardId": str(card_id)}
    except (ValueError, TypeError):
        pass
    return None

def _parse_field_refs(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        v = json.loads(raw)
        if not isinstance(v, list):
            return []
        result = []
        for x in v:
            if not isinstance(x, dict):
                continue
            region = x.get("region")
            card_id = x.get("cardId")
            if isinstance(region, str) and (isinstance(card_id, str) or isinstance(card_id, int)):
                result.append({"region": region, "cardId": str(card_id)})
        return result
    except (ValueError, TypeError):
        return []

def effective_carbon(stock, field_map: dict) -> float:
    ref = _parse_field_ref(getattr(stock, "carbon_field_ref", None))
    if ref:
        v = field_map.get(f"{ref['region']}:{ref['cardId']}")
        if isinstance(v, (int, float)):
            return v
    return stock.current_carbon

def effective_happiness(stock, field_map: dict) -> float:
    ref = _parse_field_ref(getattr(stock, "happiness_field_ref", None))
    if ref:
        v = field_map.get(f"{ref['region']}:{ref['cardId']}")
        if isinstance(v, (int, float)):
            return v
    return stock.happiness

def effective_industry_avg_carbon(stock, field_map: dict) -> float:
    refs = _parse_field_refs(getattr(stock, "industry_avg_carbon_refs", None))
    vals: list[float] = []
    for ref in refs:
        v = field_map.get(f"{ref['region']}:{ref['cardId']}")
        if isinstance(v, (int, float)):
            vals.append(v)
    if vals:
        avg = sum(vals) / len(vals)
        return round(avg * 100) / 100
    return stock.industry_avg_carbon

def _parse_pe_refs(raw) -> list[dict]:
    """解析「公司 × 产业字段」绑定（JSONField 数组；兼容旧版 JSON 字符串）。"""
    if not raw:
        return []
    value = raw
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    result: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            company_id = int(item.get("companyId"))
            field_id = int(item.get("fieldId"))
        except (TypeError, ValueError):
            continue
        if (company_id, field_id) in seen:
            continue
        seen.add((company_id, field_id))
        result.append({"companyId": company_id, "fieldId": field_id})
    return result

def _finite_positive(value) -> float | None:
    """可参与 PE 平均的数值：有限且 > 0（PE 必须为正，否则初始价无意义）。"""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) and n > 0 else None

def random_pe() -> float:
    """未绑定任何产业字段时的随机 PE：0-20（保留两位小数）。"""
    return round(random.random() * 20, 2)

def _build_pe_value_map(refs: list[dict]) -> dict[tuple[int, int], float | None]:
    """批量构建 {(companyId, fieldId): 字段当前值}；财报字段优先取进行中财年行，
    缺行回退无财年行/字段默认值——与现金绑定 resolve_field_value_or_default 同口径。"""
    pairs = {(r["companyId"], r["fieldId"]) for r in refs}
    if not pairs:
        return {}
    from apps.competition.industries.models import CompanyFieldValue, IndustryField

    field_ids = {field_id for _company_id, field_id in pairs}
    company_ids = {company_id for company_id, _field_id in pairs}
    key_of = {fid: _field_key_of(fid) for fid in field_ids}
    default_by_id: dict[int, float] = {}
    finance_keys: set[str] = set()
    for field in IndustryField.objects.filter(pk__in=field_ids):
        if field.data_table == IndustryField.DataTable.FINANCE and key_of.get(field.id):
            finance_keys.add(key_of[field.id])
        if field.default_value is None:
            continue
        n = _finite_positive(field.default_value)
        if n is not None:
            default_by_id[field.id] = n
    field_keys = [key for key in key_of.values() if key]
    val_map: dict[tuple[int, str], float] = {}
    for fv in CompanyFieldValue.objects.filter(
        company_id__in=company_ids, field_key__in=field_keys, fiscal_year__isnull=True
    ):
        n = _finite_positive(fv.value)
        if n is not None:
            val_map[(fv.company_id, fv.field_key)] = n
    if finance_keys:
        from apps.competition.fiscal.services import current_open_fiscal_year

        open_fy = current_open_fiscal_year()
        if open_fy is not None:
            # 财报字段的当前财年行覆盖无财年历史行（否则 PE 永远用建档初始值定价）
            for fv in CompanyFieldValue.objects.filter(
                company_id__in=company_ids, field_key__in=finance_keys,
                fiscal_year=open_fy,
            ):
                n = _finite_positive(fv.value)
                if n is not None:
                    val_map[(fv.company_id, fv.field_key)] = n
    result: dict[tuple[int, int], float | None] = {}
    for company_id, field_id in pairs:
        field_key = key_of.get(field_id)
        if field_key and (company_id, field_key) in val_map:
            result[(company_id, field_id)] = val_map[(company_id, field_key)]
        elif field_id in default_by_id:
            result[(company_id, field_id)] = default_by_id[field_id]
        else:
            result[(company_id, field_id)] = None
    return result

def _average_pe(refs: list[dict], value_map: dict) -> float | None:
    vals = [
        float(value)
        for ref in refs
        for value in [value_map.get((ref["companyId"], ref["fieldId"]))]
        if value is not None
    ]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)

def effective_pe(stock) -> float | None:
    """单只股票的有效 PE：有绑定字段时取均值；没有任何有效值返回 None（由调用方随机）。"""
    refs = _parse_pe_refs(getattr(stock, "pe_field_refs", None))
    pe = _average_pe(refs, _build_pe_value_map(refs)) if refs else None
    return pe

def resolve_effective_pbs(stocks: list) -> dict[int, float | None]:
    """批量计算每只股票的有效 PE（一次查库）；没有有效绑定字段的股票返回 None。"""
    refs_by_stock = {
        stock.id: _parse_pe_refs(getattr(stock, "pe_field_refs", None)) for stock in stocks
    }
    value_map = _build_pe_value_map(
        [ref for refs in refs_by_stock.values() for ref in refs]
    )
    result: dict[int, float | None] = {}
    for stock in stocks:
        pe = _average_pe(refs_by_stock[stock.id], value_map)
        result[stock.id] = pe
    return result

def apply_pb_round(stock, pe_map: dict[int, float | None] | None = None) -> None:
    """推进一轮时刷新 PE：有绑定字段取均值，没有则随机 0-20；随后重算初始价。"""
    pe = pe_map.get(stock.id) if pe_map else None
    if pe is None and pe_map is None:
        pe = effective_pe(stock)  # 未批量传映射时逐股查绑定字段
    if pe is None:
        pe = random_pe()
    stock.industry_pe = pe
    stock.init_price = compute_init_price(stock.init_net_profit, stock.total_shares, pe)
    stock.save(update_fields=["industry_pe", "init_price"])
