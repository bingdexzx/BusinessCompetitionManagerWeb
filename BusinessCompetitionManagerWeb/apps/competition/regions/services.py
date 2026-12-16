"""区域域服务：消费者需求联动重算、区域字段条件求值与公式重算。"""

from __future__ import annotations

import copy
import json
import logging
import re

from django.db.models import Q

logger = logging.getLogger(__name__)

# 公司「所在区域」字段键（地图节点区域、区域总览都按它匹配）
LOCATION_FIELD_KEY = 'location'


def recompute_region_demands(region_id: int | None) -> int:
    """消费者需求变更后重算该区域公司的公式字段，返回受影响公司数。

    公式可引用 `consumerDemand` 特殊键 = 该区域全部 ConsumerDemand 的 `quantity` 之和
    （见 industries.services._consumer_demand_total，缺省 0，不是需求条数）；
    变更任一需求后按区域触发一次公司公式重算，区域不存在/无公司时返回 0。
    """
    if not region_id:
        return 0
    from apps.competition.companies.models import Company
    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.industries.services import recompute_company_fields

    fiscal_year = current_open_fiscal_year()
    count = 0
    changed = 0
    for company in Company.objects.filter(region_id=region_id):
        changed += recompute_company_fields(
            company, fiscal_year=fiscal_year, log_source=FieldLog.Source.CALC)
        count += 1
    # 区域字段公式也可能引用 consumerDemand（该区域需求总量）
    region_changed = recompute_region_formulas(region_id)
    if changed or region_changed:
        from apps.common.broadcast import emit_resource_changed_after_commit
        from apps.common.context import get_competition_id

        if changed:
            emit_resource_changed_after_commit(
                get_competition_id(), 'companies', 'updated',
                {'reason': 'consumer-demand'})
        if region_changed:
            emit_resource_changed_after_commit(
                get_competition_id(), 'regions', 'updated',
                {'reason': 'consumer-demand'})
    return count


# ---------------------------------------------------------------- 区域字段


def current_region_fiscal_year():
    """区域字段默认读写的财年：进行中优先，否则最新财年；没有财年返回 None。"""
    from apps.competition.fiscal.models import FiscalYear

    return (
        FiscalYear.objects.filter(status=FiscalYear.Status.OPEN)
        .order_by('-year').first()
        or FiscalYear.objects.order_by('-year').first()
    )


def region_values_map(region_id: int, *, fiscal_year=None) -> dict:
    """某区域在目标财年的字段值；目标财年缺字段时回退无财年历史行。"""
    from apps.competition.regions.models import RegionFieldValue

    target = fiscal_year or current_region_fiscal_year()
    values = {}
    if target is not None:
        values.update(
            RegionFieldValue.objects
            .filter(region_id=region_id, fiscal_year=target)
            .values_list('field_key', 'value')
        )
    for key, value in (
        RegionFieldValue.objects
        .filter(region_id=region_id, fiscal_year__isnull=True)
        .values_list('field_key', 'value')
    ):
        values.setdefault(key, value)
    return values


def seed_region_values_for_fiscal_year(fy, previous_fy=None) -> int:
    """把上一财年（或首个财年时的无财年历史行）值带入新财年并重算公式。"""
    from apps.competition.regions.models import (
        Region, RegionField, RegionFieldValue,
    )

    fields = list(RegionField.objects.all().order_by('id'))
    created = 0
    for region in Region.objects.all().order_by('id'):
        existing = set(
            RegionFieldValue.objects.filter(
                region=region, fiscal_year=fy).values_list('field_key', flat=True)
        )
        previous = {}
        if previous_fy is not None:
            previous = {
                row['field_key']: row['value']
                for row in RegionFieldValue.objects.filter(
                    region=region, fiscal_year=previous_fy
                ).values('field_key', 'value')
            }
        legacy_rows = {
            row.field_key: row
            for row in RegionFieldValue.objects.filter(
                region=region, fiscal_year__isnull=True)
        }
        for field in fields:
            key = field.field_key
            if key in existing:
                continue
            if key in previous:
                RegionFieldValue.objects.create(
                    region=region, field_key=key, fiscal_year=fy,
                    value=copy.deepcopy(previous[key]), version=1,
                )
                created += 1
            elif key in legacy_rows:
                legacy = legacy_rows[key]
                legacy.fiscal_year = fy
                legacy.save(update_fields=['fiscal_year', 'updated_at'])
                created += 1
    return created


def _company_field_value(company_id: int, field_key: str):
    from apps.competition.industries.models import CompanyFieldValue

    row = CompanyFieldValue.objects.filter(
        company_id=company_id, field_key=field_key, fiscal_year__isnull=True,
    ).first()
    return row.value if row is not None else None


_LOCATION_SEP = re.compile(r'[,，、;；/|]+')


def _location_tokens(raw) -> set[str]:
    """公司「所在区域」值 → 区域名集合：支持单个名称、逗号/顿号分隔、JSON 数组。"""
    if raw is None:
        return set()
    value = raw
    if isinstance(value, str):
        text = value.strip()
        if text.startswith('[') or text.startswith('"'):
            try:
                value = json.loads(text)
            except (ValueError, TypeError):
                value = text
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip() for item in value if str(item).strip()}
    parts = _LOCATION_SEP.split(str(value))
    return {part.strip() for part in parts if part.strip()}


def company_belongs_to_region(company, region) -> bool:
    """公司是否属于该区域：``Company.region`` 指向它，或「所在区域」包含该区域名。

    所在区域支持多值：``"华东,华南"``、``"华东、华南"``、``["华东","华南"]`` 均可。
    """
    if company.region_id and company.region_id == region.id:
        return True
    location = _company_field_value(company.id, LOCATION_FIELD_KEY)
    return (region.name or '').strip() in _location_tokens(location)


_UNSET = object()


def company_region_names(company, location_value=_UNSET) -> list[str]:
    """公司所属区域名列表：``Company.region`` 优先，再补「所在区域」字段中的其他区域名。

    ``location_value`` 可传预取到的字段值（``None`` 表示没有该值），避免批量读取时重复查询。
    """
    names: list[str] = []
    if company.region_id:
        primary = (company.region.name or '').strip()
        if primary:
            names.append(primary)
    if location_value is _UNSET:
        location_value = _company_field_value(company.id, LOCATION_FIELD_KEY)
    for name in sorted(_location_tokens(location_value)):
        if name not in names:
            names.append(name)
    return names


def read_region_value(region_id: int, field_key: str, default=None, *,
                      fiscal_year=None):
    from apps.competition.regions.models import RegionFieldValue

    target = fiscal_year or current_region_fiscal_year()
    if target is not None:
        row = RegionFieldValue.objects.filter(
            region_id=region_id, field_key=field_key, fiscal_year=target).first()
        if row is not None:
            return row.value
    legacy = RegionFieldValue.objects.filter(
        region_id=region_id, field_key=field_key, fiscal_year__isnull=True).first()
    return legacy.value if legacy is not None else default


def write_region_value(region_id: int, field_key: str, value, *,
                       fiscal_year=None):
    """写区域字段值（version+1），随后按公式重算依赖该值的区域字段。"""
    target = fiscal_year or current_region_fiscal_year()
    row = _write_region_value_raw(region_id, field_key, value, fiscal_year=target)
    recompute_region_formulas(region_id, fiscal_year=target)
    return row


def _write_region_value_raw(region_id: int, field_key: str, value, *,
                            fiscal_year=None):
    """只写值，不做公式重算（供公式重算内部使用，避免递归）。"""
    from apps.competition.regions.models import RegionFieldValue

    target = fiscal_year or current_region_fiscal_year()
    if target is None:
        row, created = RegionFieldValue.objects.get_or_create(
            region_id=region_id, field_key=field_key, fiscal_year=None,
            defaults={'value': value, 'version': 1},
        )
        if not created:
            row.value = value
            row.version += 1
            row.save(update_fields=['value', 'version', 'updated_at'])
        return row

    row = RegionFieldValue.objects.filter(
        region_id=region_id, field_key=field_key, fiscal_year=target).first()
    if row is None:
        # 旧的无财年行在第一次写入该财年时直接迁入，避免留下一份可被误读的旧值时。
        legacy = RegionFieldValue.objects.filter(
            region_id=region_id, field_key=field_key, fiscal_year__isnull=True).first()
        if legacy is not None:
            legacy.fiscal_year = target
            legacy.value = value
            legacy.version += 1
            legacy.save(update_fields=['fiscal_year', 'value', 'version', 'updated_at'])
            return legacy
        return RegionFieldValue.objects.create(
            region_id=region_id, field_key=field_key, fiscal_year=target,
            value=value, version=1,
        )
    row.value = value
    row.version += 1
    row.save(update_fields=['value', 'version', 'updated_at'])
    return row


def region_formula_specs() -> dict:
    """{字段键: 公式}：只含 NUMBER 且 formula 非空的区域字段。"""
    from apps.competition.regions.models import RegionField

    specs = {}
    for field in RegionField.objects.exclude(formula='').only(
            'field_key', 'formula', 'field_type'):
        if field.field_type == 'NUMBER' and (field.formula or '').strip():
            specs[field.field_key] = field.formula.strip()
    return specs


def _formula_order(specs: dict) -> list:
    """按依赖拓扑排序；成环的字段跳过（避免死循环）。"""
    from apps.competition.industries.formula_graph import cycle_members, formula_references

    cyclic = set(cycle_members(specs)) if specs else set()
    order: list[str] = []
    remaining = {key: value for key, value in specs.items() if key not in cyclic}
    guard = 0
    while remaining and guard < 200:
        guard += 1
        progressed = False
        for key in list(remaining):
            refs = formula_references(remaining[key]) & set(remaining)
            refs.discard(key)
            if refs <= set(order):
                order.append(key)
                remaining.pop(key)
                progressed = True
        if not progressed:
            break
    return order


def recompute_region_formulas(region_id: int, *, fiscal_year=None) -> list:
    """按公式重算某区域的公式字段；返回被改动的字段键。"""
    if not region_id:
        return []
    specs = region_formula_specs()
    if not specs:
        return []
    from apps.competition.industries.services import FormulaError, evaluate_formula
    from apps.competition.regions.models import RegionField, RegionFieldValue

    target = fiscal_year or current_region_fiscal_year()
    target_values = {}
    legacy_values = {}
    rows = RegionFieldValue.objects.filter(region_id=region_id)
    if target is not None:
        rows = rows.filter(Q(fiscal_year=target) | Q(fiscal_year__isnull=True))
    else:
        rows = rows.filter(fiscal_year__isnull=True)
    for row in rows.values('field_key', 'value', 'fiscal_year_id'):
        if row['fiscal_year_id'] is None:
            legacy_values[row['field_key']] = row['value']
        else:
            target_values[row['field_key']] = row['value']
    values = dict(legacy_values)
    values.update(target_values)
    # 公式可能引用没有值的字段，用它的默认值兜底
    defaults = {
        row['field_key']: row['default_value']
        for row in RegionField.objects.all().values('field_key', 'default_value')
    }
    # 内置字段：该区域的消费者需求总量（与公司字段公式的 consumerDemand 同口径）
    from apps.competition.industries.services import region_consumer_demand_total
    values.setdefault('consumerDemand', region_consumer_demand_total(region_id))

    changed: list[str] = []
    for key in _formula_order(specs):
        try:
            result = evaluate_formula(specs[key], {**defaults, **values})
        except FormulaError:
            continue
        except Exception:
            logger.debug('区域字段公式计算失败 field=%s', key, exc_info=True)
            continue
        if target is not None:
            if key in target_values and target_values[key] == result:
                continue
            _write_region_value_raw(region_id, key, result, fiscal_year=target)
            target_values[key] = result
            values[key] = result
            changed.append(key)
        elif values.get(key) != result:
            _write_region_value_raw(region_id, key, result, fiscal_year=None)
            values[key] = result
            changed.append(key)
    return changed


def map_overview(competition_id=None):
    """区域总览（含卡片实时值）：委托视图层既有聚合，供股票等模块复用。"""
    from apps.competition.regions.views import _map_overview

    return _map_overview()
