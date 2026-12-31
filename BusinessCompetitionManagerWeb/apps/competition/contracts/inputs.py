"""合同输入校验与富化：引用/列表输入解析、必填校验、上下文输入富化。"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import json
import math
import logging
from apps.common import context as ctx
from apps.competition.contracts.audit import write_field_log
from apps.competition.contracts.errors import (
    CheckFailedError, ContractError, ContractPermissionError,
)
from apps.competition.contracts.models import (
    Contract, ContractConfirmation, ContractFieldEffect, ContractModRequest, NumberSequence,
)
from apps.competition.contracts.region_effects import apply_region_effect
from apps.competition.contracts.values import (
    effect_after, ensure_numeric_effect, resolve_effect_company,
)
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.ledger.models import ContractFreeze
from plugins_runtime import ops
logger = logging.getLogger('apps.competition.contracts.engine')

REF_PREFIX = 'REF'

LIST_PREFIX = 'LIST'

def _selection_table(raw_type) -> str:
    text = str(raw_type or '').strip()
    if ':' not in text:
        return ''
    return text.split(':', 1)[1].strip().lower()

def _selection_id(value) -> int | None:
    """REF 输入值 ``{'id': ...}`` 的条目 ID。"""
    if not isinstance(value, dict):
        return None
    raw = value.get('id')
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None

def _selection_quantity(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None

def _selection_item(table: str, raw_id, cache: dict | None = None):
    """按「表键 + 条目 ID」解析下拉选中项：``{id, name, data}``。

    ``data`` 是该条目当前的原始字段；动态类型不包含关系数据，关系仍用 ctx.links。
    """
    try:
        rid = int(str(raw_id).strip())
    except (TypeError, ValueError):
        return None
    if rid <= 0:
        return None
    table = str(table or '').strip().lower()
    cache_key = (table, rid)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    try:
        item = _resolve_selection_item(table, rid)
    except RuntimeError:
        # 无比赛库上下文（如单元测试直接调用校验函数）
        logger.debug('合同选择项解析缺少比赛库上下文 table=%s id=%s', table, rid)
        item = None
    except Exception:  # noqa: BLE001 —— 查询失败不能当成“引用存在”
        logger.warning(
            '合同选择项解析失败 table=%s id=%s', table, rid, exc_info=True)
        item = None
    if cache is not None:
        cache[cache_key] = item
    return item

def _resolve_selection_item(table: str, rid: int):
    if table in ('map_nodes', 'cities'):
        from apps.competition.basedata.models import MapNode

        qs = MapNode.objects.select_related('node_type').filter(pk=rid)
        if table == 'cities':
            qs = qs.filter(node_type__name='城市点位')
        node = qs.first()
        if node is None:
            return None
        return {
            'id': node.pk,
            'name': node.name,
            'data': {
                'name': node.name,
                'node_type': node.node_type.name if node.node_type_id else '',
                'x': node.x,
                'y': node.y,
                'region': node.region or '',
                'city': node.city or '',
            },
        }
    if table == 'companies':
        from apps.competition.companies.models import Company

        company = Company.objects.filter(pk=rid).first()
        if company is None:
            return None
        return {
            'id': company.pk,
            'name': company.name,
            'data': {'name': company.name, 'industry': company.industry_key or ''},
        }
    if table == 'regions':
        from apps.competition.regions.models import Region

        region = Region.objects.filter(pk=rid).first()
        if region is None:
            return None
        return {'id': region.pk, 'name': region.name, 'data': {'name': region.name}}

    from apps.competition.basedata import dataschema, dataschema_storage as storage
    from apps.competition.basedata.models import DataModelRecord, DataModelType

    type_obj = DataModelType.objects.filter(key=table).first()
    if type_obj is None:
        return None
    record = (DataModelRecord.objects
              .select_related('type')
              .filter(pk=rid, type=type_obj)
              .first())
    if record is None:
        return None
    storage.attach_record_data([record])
    return {
        'id': record.pk,
        'name': record.name,
        'data': dataschema.raw_record_data(record),
    }

def _validate_ref_input(schema, value) -> list:
    """REF 输入：单个 ``{id, name}``，按 ID 校验条目存在。"""
    label = schema.get('label') or schema.get('key')
    if value is None or value == '' or value == {}:
        return [] if schema.get('optional') else [f'缺少输入项 {label}']
    if not isinstance(value, dict):
        return [f'输入项「{label}」格式不正确']
    rid = _selection_id(value)
    if rid is None:
        return [f'输入项「{label}」缺少有效的条目 ID']
    table = _selection_table(schema.get('type'))
    if not table:
        return [f'输入项「{label}」未配置数据表']
    if _selection_item(table, rid) is None:
        return [f'输入项「{label}」选中的条目不存在']
    return []

def _validate_list_input(schema, value) -> list:
    """LIST 输入：有序行 ``[{id, name, quantity}]``（数量隐含，不再有自定义行字段）。

    ``optional=True`` 的清单允许整项留空；每行数量必须大于 0。
    """
    label = schema.get('label') or schema.get('key')
    if value is None or value == '':
        rows = None
    elif isinstance(value, list):
        rows = value
    else:
        return [f'{label} 格式不正确']
    if not rows:
        return [] if schema.get('optional') else [f'缺少输入项 {label}']
    problems = []
    min_items = schema.get('minItems')
    if min_items is not None and len(rows) < int(min_items):
        problems.append(f'{label} 至少需要 {min_items} 行')
    table = _selection_table(schema.get('type'))
    if not table:
        problems.append(f'{label} 未配置数据表')
        return problems
    item_label = schema.get('itemLabel') or '条目'
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            problems.append(f'{label} 第 {index} 行格式不正确')
            continue
        rid = _selection_id(row)
        if rid is None:
            problems.append(f'{label} 第 {index} 行缺少{item_label}')
            continue
        quantity = _selection_quantity(row.get('quantity'))
        if quantity is None:
            problems.append(f'{label} 第 {index} 行缺少或填写了错误的数量')
        elif quantity <= 0:
            problems.append(f'{label} 第 {index} 行的数量必须大于 0')
        if _selection_item(table, rid) is None:
            selected_name = row.get('name') or rid
            problems.append(
                f'{label} 第 {index} 行的{item_label}「{selected_name}」不存在')
    return problems

def enrich_context_inputs(module, inputs) -> dict:
    """把合同输入中的选中项解析成插件可直接遍历的富对象。

    - ``REF:<table>``：``{id, name, data}``
    - ``LIST:<table>``：按提交顺序的 ``[{id, name, quantity, data}]``
    - 其他普通输入原样透传；数据不落库，每次执行按当前数据模型解析。
    """
    raw_inputs = inputs if isinstance(inputs, dict) else {}
    schema_by_key = {
        str(schema.get('key')): schema
        for schema in (getattr(module, 'INPUT_SCHEMA', []) or [])
        if isinstance(schema, dict) and schema.get('key')
    }
    cache: dict = {}
    result = {}
    for key, value in raw_inputs.items():
        schema = schema_by_key.get(str(key))
        raw_type = str((schema or {}).get('type') or '').upper()
        if raw_type in ('NUMBER', 'INTEGER') and isinstance(value, str) and value.strip():
            try:
                number = float(value)
            except (ValueError, OverflowError) as exc:
                raise ContractError(f'输入项 {key} 必须是有效数字') from exc
            if not math.isfinite(number) or (raw_type == 'INTEGER' and not number.is_integer()):
                raise ContractError(f'输入项 {key} 数字无效')
            result[key] = int(number) if raw_type == 'INTEGER' else number
        elif raw_type.startswith(REF_PREFIX):
            result[key] = _enrich_ref_value(schema, value, cache)
        elif raw_type.startswith(LIST_PREFIX):
            result[key] = _enrich_list_value(schema, value, cache)
        else:
            result[key] = value
    return result

def _enrich_ref_value(schema, value, cache: dict):
    if not isinstance(value, dict):
        return value
    table = _selection_table(schema.get('type'))
    info = _selection_item(table, _selection_id(value), cache) if table else None
    if info is None:
        if not value and schema.get('optional'):
            return None
        raise ContractError(f'输入项 {schema["key"]} 引用的条目已失效，请重新选择')
    return {'id': info['id'], 'name': info['name'], 'data': info['data']}

def _enrich_list_value(schema, value, cache: dict):
    if not isinstance(value, list):
        return value
    table = _selection_table(schema.get('type'))
    rows = []
    for row in value:
        if not isinstance(row, dict):
            rows.append(row)
            continue
        info = _selection_item(table, _selection_id(row), cache) if table else None
        if info is None:
            raise ContractError(f'输入项 {schema["key"]} 引用的条目已失效，请重新选择')
        enriched = {
            'id': info['id'],
            'name': info['name'],
            'quantity': _selection_quantity(row.get('quantity')),
            'data': info['data'],
        }
        rows.append(enriched)
    return rows

def _validate_inputs(module, parties, inputs, *, require_party_roles: bool = True) -> list:
    import math
    if not isinstance(inputs, dict):
        return ['合同输入必须为对象']
    problems = []
    known_roles = {p['role']: p for p in module.PARTY_ROLES}
    seen_roles = set()
    for p in parties:
        role = p.get('role')
        if not isinstance(role, str):
            problems.append('参与方角色格式错误')
            continue
        if role not in known_roles:
            problems.append(f'未知参与方角色 {role}')
        elif role in seen_roles:
            problems.append(f'参与方角色重复 {role}')
        elif not p.get('companyId'):
            problems.append(f'参与方 {role} 缺少公司')
        seen_roles.add(role)
    if require_party_roles:
        for role, spec in known_roles.items():
            if not spec.get('optional') and role not in seen_roles:
                problems.append(
                    f'缺少必选参与方 {spec.get("label") or role}')
    for s in module.INPUT_SCHEMA:
        value = (inputs or {}).get(s['key'])
        raw_type = str(s.get('type') or '').upper()
        if raw_type.startswith(LIST_PREFIX):
            problems.extend(_validate_list_input(s, value))
            continue
        if raw_type.startswith(REF_PREFIX):
            problems.extend(_validate_ref_input(s, value))
            continue
        if isinstance(value, str):
            value = value.strip()
        # 普通输入项沿用原校验；REF/LIST 的选填例外在各自校验函数里处理
        if raw_type in ('NUMBER', 'INTEGER') and value not in (None, ''):
            try:
                valid = not isinstance(value, bool) and math.isfinite(float(value))
                if raw_type == 'INTEGER':
                    valid = valid and float(value).is_integer()
            except (ValueError, TypeError, OverflowError):
                valid = False
            if not valid:
                problems.append(f'输入项 {s.get("label") or s["key"]} 必须是有效数字')
                continue
        if s.get('type') == 'BOOLEAN':
            if value is not None and not isinstance(value, bool):
                problems.append(f'输入项 {s.get("label") or s["key"]} 必须是布尔值')
            if value is None:
                problems.append(f'缺少输入项 {s.get("label") or s["key"]}')
        elif value in (None, '') or value == [] or value == {}:
            problems.append(f'缺少输入项 {s.get("label") or s["key"]}')
        for bound, label, op in (('min', '小于最小值', '<'), ('max', '大于最大值', '>')):
            if s.get(bound) is None:
                continue
            try:
                number = float(value)
                limit = float(s[bound])
            except (TypeError, ValueError):
                continue
            if (op == '<' and number < limit) or (op == '>' and number > limit):
                problems.append(
                    f'{s.get("label") or s["key"]} {label} {s[bound]}')
    return problems
