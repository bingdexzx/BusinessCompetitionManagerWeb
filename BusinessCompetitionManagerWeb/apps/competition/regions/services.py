"""区域域服务：消费者需求联动重算、区域字段条件求值与公式重算。"""

from __future__ import annotations

import json
import logging
import re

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
    from apps.competition.industries.services import recompute_company_fields

    count = 0
    for company in Company.objects.filter(region_id=region_id):
        recompute_company_fields(company)
        count += 1
    # 区域字段公式也可能引用 consumerDemand（该区域需求总量）
    recompute_region_formulas(region_id)
    return count


# ---------------------------------------------------------------- 区域字段

CONDITION_OPS = ('eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in')
CONDITION_SOURCES = ('COMPANY', 'REGION')


def validate_condition(condition) -> tuple[dict, str]:
    """校验并归一区域字段的修改条件；返回 ``(condition, error)``，空条件表示不限制。

    条件来源 ``source``：``COMPANY``（公司实体字段，默认）/ ``REGION``（目标区域的其他区域字段）。
    """
    if not condition:
        return {}, ''
    if not isinstance(condition, dict):
        return {}, '条件必须是 JSON 对象'
    source = str(condition.get('source') or 'COMPANY').upper()
    if source not in CONDITION_SOURCES:
        return {}, f'条件来源不支持：{source}'
    field_key = str(condition.get('fieldKey') or condition.get('field') or '').strip()
    if not field_key:
        return {}, '条件字段必填'
    op = str(condition.get('op') or 'eq').strip()
    if op not in CONDITION_OPS:
        return {}, f'条件运算符不支持：{op}'
    if 'value' not in condition:
        return {}, '条件值必填'
    return {'source': source, 'fieldKey': field_key, 'op': op, 'value': condition.get('value')}, ''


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


def _region_field_value(region_id: int, field_key: str):
    from apps.competition.regions.models import RegionField, RegionFieldValue

    row = RegionFieldValue.objects.filter(
        region_id=region_id, field_key=field_key).first()
    if row is not None:
        return row.value
    definition = RegionField.objects.filter(field_key=field_key).first()
    return definition.default_value if definition is not None else None


def _compare(actual, op: str, expected) -> bool:
    if op == 'in':
        candidates = expected if isinstance(expected, (list, tuple)) else [expected]
        return actual in candidates
    if op in ('gt', 'gte', 'lt', 'lte'):
        try:
            left, right = float(actual), float(expected)
        except (TypeError, ValueError):
            return False
        return {
            'gt': left > right,
            'gte': left >= right,
            'lt': left < right,
            'lte': left <= right,
        }[op]
    if op == 'ne':
        return actual != expected
    return actual == expected


def evaluate_condition(company, region, condition) -> tuple[bool, str]:
    """判断是否满足区域字段的修改条件；返回 ``(ok, 原因)``。

    ``condition.source`` = REGION 时读目标区域的其他区域字段值，否则读公司实体字段值。
    """
    if not condition:
        return True, ''
    field_key = condition.get('fieldKey') or ''
    if not field_key:
        return True, ''
    source = str(condition.get('source') or 'COMPANY').upper()
    op = condition.get('op') or 'eq'
    expected = condition.get('value')
    if source == 'REGION':
        actual = _region_field_value(region.id, field_key)
        label = f'区域字段 {field_key}'
    else:
        actual = _company_field_value(company.id, field_key)
        label = f'公司字段 {field_key}'

    if _compare(actual, op, expected):
        return True, ''
    return False, f'{label} 当前值 {actual!r} 不满足条件「{op} {expected!r}」'


def read_region_value(region_id: int, field_key: str, default=None):
    from apps.competition.regions.models import RegionFieldValue

    row = RegionFieldValue.objects.filter(
        region_id=region_id, field_key=field_key).first()
    return row.value if row is not None else default


def write_region_value(region_id: int, field_key: str, value):
    """写区域字段值（version+1），随后按公式重算依赖该值的区域字段。"""
    row = _write_region_value_raw(region_id, field_key, value)
    recompute_region_formulas(region_id)
    return row


def _write_region_value_raw(region_id: int, field_key: str, value):
    """只写值，不做公式重算（供公式重算内部使用，避免递归）。"""
    from apps.competition.regions.models import RegionFieldValue

    row, created = RegionFieldValue.objects.get_or_create(
        region_id=region_id, field_key=field_key,
        defaults={'value': value, 'version': 1},
    )
    if not created:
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


def recompute_region_formulas(region_id: int) -> list:
    """按公式重算某区域的公式字段；返回被改动的字段键。"""
    if not region_id:
        return []
    specs = region_formula_specs()
    if not specs:
        return []
    from apps.competition.industries.services import FormulaError, evaluate_formula
    from apps.competition.regions.models import RegionField, RegionFieldValue

    values = {
        row['field_key']: row['value']
        for row in RegionFieldValue.objects.filter(
            region_id=region_id).values('field_key', 'value')
    }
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
        if values.get(key) != result:
            _write_region_value_raw(region_id, key, result)
            values[key] = result
            changed.append(key)
    return changed
