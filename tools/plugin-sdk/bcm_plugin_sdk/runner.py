"""本地试跑合同插件：不启动 Django / 数据库，直接用测试用例跑 check/apply。

用法::

    python -m bcm_plugin_sdk run plugins/contract_x.py
    python -m bcm_plugin_sdk run plugins/contract_x.py --case case.json --json

用例 JSON（单个对象，或 ``{"cases": [...]}`` 批量）::

    {
      "name": "库存充足",
      "parties": {
        "buyer": {"company": "买方公司", "fields": {"cash": 1000}},
        "seller": {"company": "卖方公司", "fields": {"原料库存": {"铁": 10}}}
      },
      "inputs": {
        "原料清单": [{"id": 1, "name": "铁", "quantity": 5}],
        "交货城市": {"id": 2, "name": "松平"}
      },
      "field_types": {"原料库存": "DICT", "cash": "NUMBER"},
      "industries": {"seller": "manufacturer"},
      "items": {"materials": {"铁": {"price": 10, "capacity": 100}}},
      "links": {
        "parts": {
          "齿轮": [
            {"relation": "parts.materials", "direction": "out",
             "attrs": {"ratio": 2}, "type": "materials", "name": "铁",
             "data": {"price": 10}}
          ]
        }
      },
      "region_fields": {"长平省": {"capacity": 100}}
    }

- ``parties`` 每个参与方可以直接带 ``fields`` 作为该参与方的模拟数据；
  也支持数组写法 ``[{"role": "buyer", "company": "...", "fields": {...}}]``；
- 兼容旧的顶层 ``fields`` 写法；同一字段两处都写时顶层 ``fields`` 覆盖参与方内的值；
- REF/LIST 用例输入使用合同保存形状 ``{id, name}`` / ``[{id, name, quantity}]``；
  本地没有比赛库，插件读到的 ``data`` 由输入里的 ``data`` 显式提供，或由
  ``items[表键][name]`` 自动补入（没有则空字典）。``items`` 同时对应 ``ctx.item/items``；
  ``basedata`` 对应 ``ctx.basedata``；
- ``links`` 对应 ``ctx.links``：按「表名 → {记录名: [关系对象]}」注入，可按 relation/direction 过滤；
- 必选参与方需要在 ``parties`` 中给出；缺失时仍会用角色名占位跑 check/apply，
  但「提交前校验」会报缺少参与方或缺少公司；
- 不写 ``--case`` 时按 INPUT_SCHEMA 自动生成一份占位输入，用于冒烟。

输出 check 的问题、apply 产出的效果，以及**用 plugins_runtime 算子模拟落账后的字段值**
（不写任何真实数据）；会按 ``field_types`` 校验写值与目标字段类型是否匹配：
NUMBER 字段按服务端口径校验，DICT/LIST 字段的 ADD/SUB 增减值必须分别是对象/数组，
其他标量字段不允许 ADD/SUB。
"""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import sys
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ._runtime import ops
from ._runtime.api import ContractContext, Effect, IndustryContext
from .validate import validate_file

OPS = set(ops.OPS)


class LocalRunError(Exception):
    """本地试跑无法开始（插件/用例读取或签名问题）。"""


def _to_jsonable(value):
    if isinstance(value, Decimal):
        return float(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_jsonable(v) for v in value]
    return str(value)


def _text(value) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(_to_jsonable(value), ensure_ascii=False, sort_keys=True)
    return str(value)


def load_plugin_local(path):
    """静态校验后加载插件，注入 Effect/ContractContext/IndustryContext（与平台 loader 一致）。"""
    path = Path(path)
    if not path.exists():
        raise LocalRunError(f'插件文件不存在：{path}')
    problems = validate_file(path)
    if problems:
        raise LocalRunError('插件静态校验未通过：\n' + '\n'.join(f'  - {p}' for p in problems))

    module_name = f'bcm_local_plugin_{path.stem}_{uuid.uuid4().hex[:8]}'
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise LocalRunError(f'无法加载插件：{path}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        raise LocalRunError(f'插件加载失败：{type(exc).__name__}: {exc}') from exc
    finally:
        sys.modules.pop(module_name, None)

    module.Effect = Effect
    module.ContractContext = ContractContext
    module.IndustryContext = IndustryContext
    if not getattr(module, 'CONTRACT_KEY', ''):
        raise LocalRunError('不是合同插件：缺少 CONTRACT_KEY；产业插件请用 check 做静态校验')
    for name in ('check', 'apply'):
        if not callable(getattr(module, name, None)):
            raise LocalRunError(f'合同插件缺少 {name}(ctx)')
    return module


def _synthesize_inputs(schema) -> dict:
    values = {}
    for item in schema or []:
        if not isinstance(item, dict) or not item.get('key'):
            continue
        key = item['key']
        field_type = str(item.get('type') or 'TEXT').upper()
        if field_type.startswith('LIST'):
            values[key] = [{'id': 1, 'name': '示例', 'quantity': 1, 'data': {}}]
        elif field_type.startswith('NUMBER'):
            minimum = item.get('min')
            values[key] = minimum if isinstance(minimum, (int, float)) else 1
        elif field_type.startswith('BOOL'):
            values[key] = True
        elif field_type.startswith('REF'):
            values[key] = {'id': 1, 'name': '示例', 'data': {}}
        else:
            values[key] = '示例'
    return values


def _enrich_live_inputs(module, inputs, items) -> dict:
    """本地模拟服务端：按 schema 把 REF/LIST 输入补成带 data 的插件视图。

    本地没有比赛数据库，因此 data 只能来自用例 inputs 里显式写出的 ``data``，
    或 ``items[表名][名称]``；两者都没有时给空字典。
    """
    if not isinstance(inputs, dict):
        return {}
    schemas = {
        str(item.get('key')): item
        for item in (getattr(module, 'INPUT_SCHEMA', []) or [])
        if isinstance(item, dict) and item.get('key')
    }
    result = {}
    for key, value in inputs.items():
        schema = schemas.get(str(key)) or {}
        raw_type = str(schema.get('type') or '').upper()
        table = raw_type.split(':', 1)[1].strip().lower() if ':' in raw_type else ''
        table_items = (
            items.get(table) if isinstance(items, dict) and table else {}
        )

        def data_of(row):
            if not isinstance(row, dict):
                return {}
            provided = row.get('data')
            if isinstance(provided, dict):
                return dict(provided)
            name = str(row.get('name') or '').strip()
            if name and isinstance(table_items, dict):
                record = table_items.get(name)
                if isinstance(record, dict):
                    return dict(record)
            return {}

        if raw_type.startswith('LIST') and isinstance(value, list):
            rows = []
            for row in value:
                if not isinstance(row, dict):
                    rows.append(row)
                    continue
                quantity = row.get('quantity')
                try:
                    quantity = float(quantity)
                except (TypeError, ValueError):
                    pass
                rows.append({
                    'id': row.get('id'),
                    'name': str(row.get('name') or ''),
                    'quantity': quantity,
                    'data': data_of(row),
                })
            result[key] = rows
        elif raw_type.startswith('REF') and isinstance(value, dict):
            result[key] = {
                'id': value.get('id'),
                'name': str(value.get('name') or ''),
                'data': data_of(value),
            }
        else:
            result[key] = value
    return result


def _default_case(module) -> dict:
    roles = [str(r.get('role')) for r in (getattr(module, 'PARTY_ROLES', []) or [])
             if isinstance(r, dict) and r.get('role')]
    return {
        'name': '自动生成输入，未提供 --case',
        'parties': {role: role for role in roles},
        'inputs': _synthesize_inputs(getattr(module, 'INPUT_SCHEMA', [])),
        'fields': {},
        'notes': ['未提供 --case：使用自动生成的占位输入与空字段初值，结果仅供冒烟；'
                  '验证具体业务请写用例文件。'],
    }


def _read_case_file(path) -> list[dict]:
    try:
        doc = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except Exception as exc:  # noqa: BLE001
        raise LocalRunError(f'读取测试用例失败：{exc}') from exc
    if isinstance(doc, list):
        cases = doc
    elif isinstance(doc, dict) and isinstance(doc.get('cases'), list):
        cases = doc['cases']
    else:
        cases = [doc]
    if not cases or not all(isinstance(case, dict) for case in cases):
        raise LocalRunError('测试用例必须是对象、对象数组，或 {"cases": [...]}')
    return cases


def _parse_party_specs(module, case):
    """解析 parties：支持角色 → 公司名、角色 → 模拟对象，或参与方数组。"""
    raw_parties = case.get('parties') or {}
    # 仅保留用例显式提供的参与方；缺失角色交给提交前校验报告，不要在这里
    # 用角色名伪造公司（尤其是 optional 角色，否则本地行为会和正式合同不同）。
    parties = {}
    party_fields = {}
    party_industries = {}

    def add_party(role, spec):
        role = str(role)
        if isinstance(spec, str):
            company = spec or role
            fields = {}
            industry = None
        elif isinstance(spec, dict):
            company = str(spec.get('company') or spec.get('name') or role)
            fields = spec.get('fields') or {}
            if not isinstance(fields, dict):
                raise LocalRunError(f'参与方 {role} 的 fields 必须是对象')
            industry = spec.get('industry')
        else:
            raise LocalRunError(f'参与方 {role} 必须是公司名或对象')
        parties[role] = company or role
        if fields:
            party_fields.setdefault(role, {}).update(fields)
        if industry:
            party_industries[role] = industry

    if isinstance(raw_parties, dict):
        for role, spec in raw_parties.items():
            add_party(role, spec)
    elif isinstance(raw_parties, list):
        for index, item in enumerate(raw_parties, 1):
            if not isinstance(item, dict) or not item.get('role'):
                raise LocalRunError(f'parties[{index}] 必须包含 role')
            add_party(item['role'], item)
    else:
        raise LocalRunError(
            'parties 必须是对象或数组：角色 → 公司名/模拟对象，或 {role, company, fields}')
    name_to_role = {company: role for role, company in parties.items()}
    return parties, party_fields, party_industries, name_to_role


def _provided_parties(case: dict) -> tuple[dict[str, str], list[str]]:
    """只读取 case.parties 里显式给出的参与方，不做默认补全，供预检查使用。"""
    raw = case.get('parties')
    provided: dict[str, str] = {}
    problems: list[str] = []
    if raw is None:
        return provided, problems
    if isinstance(raw, dict):
        for role, spec in raw.items():
            role_text = str(role).strip()
            if not role_text:
                problems.append('parties 中存在空角色')
                continue
            if isinstance(spec, str):
                company = spec.strip()
            elif isinstance(spec, dict):
                company = str(spec.get('company') or spec.get('name') or '').strip()
            else:
                problems.append(f'参与方 {role_text} 必须是公司名或对象')
                continue
            provided[role_text] = company
    elif isinstance(raw, list):
        for index, item in enumerate(raw, 1):
            if not isinstance(item, dict) or not str(item.get('role') or '').strip():
                problems.append(f'parties[{index}] 必须包含 role')
                continue
            role = str(item['role']).strip()
            if role in provided:
                problems.append(f'参与方角色重复 {role}')
                continue
            company = str(item.get('company') or item.get('name') or '').strip()
            provided[role] = company
    else:
        problems.append('parties 必须是对象或数组')
    return provided, problems


def _precheck_case(module, case: dict) -> tuple[list[str], list[str]]:
    """模拟正式提交前的输入校验；REF/LIST 基础表存在性本地无法校验。"""
    problems: list[str] = []
    notes: list[str] = []
    provided, party_problems = _provided_parties(case)
    problems.extend(party_problems)
    roles = [r for r in (getattr(module, 'PARTY_ROLES', []) or [])
             if isinstance(r, dict) and r.get('role')]
    known = {str(role['role']): role for role in roles}
    for role, spec in known.items():
        label = str(spec.get('label') or role)
        if not spec.get('optional') and role not in provided:
            problems.append(f'缺少必选参与方 {label}')
        if role in provided and not provided[role]:
            problems.append(f'参与方 {label} 缺少公司')
    for role in provided:
        if role not in known:
            problems.append(f'未知参与方角色 {role}')

    inputs = case.get('inputs')
    if inputs is None:
        inputs = {}
    if not isinstance(inputs, dict):
        problems.append('inputs 必须是对象')
        inputs = {}
    unresolved_refs: list[str] = []
    for schema in getattr(module, 'INPUT_SCHEMA', []) or []:
        if not isinstance(schema, dict) or not schema.get('key'):
            continue
        key = str(schema['key'])
        label = str(schema.get('label') or key)
        raw_type = str(schema.get('type') or '').upper()
        value = inputs.get(key)
        if raw_type.startswith('LIST'):
            table = raw_type.split(':', 1)[1].strip().lower() if ':' in raw_type else ''
            if table:
                unresolved_refs.append(label)
            rows = value if isinstance(value, list) else None
            if not rows:
                if not schema.get('optional'):
                    problems.append(f'缺少输入项 {label}')
                continue
            min_items = schema.get('minItems')
            if min_items is not None and len(rows) < int(min_items):
                problems.append(f'{label} 至少需要 {min_items} 行')
            item_label = str(schema.get('itemLabel') or '条目')
            for index, row in enumerate(rows, 1):
                if not isinstance(row, dict):
                    problems.append(f'{label} 第 {index} 行格式不正确')
                    continue
                rid = row.get('id')
                if rid is None or isinstance(rid, bool):
                    problems.append(f'{label} 第 {index} 行缺少{item_label} ID')
                    continue
                try:
                    quantity = float(row.get('quantity'))
                except (TypeError, ValueError):
                    problems.append(f'{label} 第 {index} 行缺少或填写了错误的数量')
                    continue
                if not (quantity > 0):
                    problems.append(f'{label} 第 {index} 行的数量必须大于 0')
            continue
        if raw_type.startswith('REF'):
            table = raw_type.split(':', 1)[1].strip().lower() if ':' in raw_type else ''
            if table:
                unresolved_refs.append(label)
            if value is None or value == '' or value == {}:
                if not schema.get('optional'):
                    problems.append(f'缺少输入项 {label}')
                continue
            if not isinstance(value, dict):
                problems.append(f'输入项「{label}」格式不正确')
                continue
            if value.get('id') is None or isinstance(value.get('id'), bool):
                problems.append(f'输入项「{label}」缺少有效的条目 ID')
            continue
        if raw_type == 'BOOLEAN':
            if value is None:
                problems.append(f'缺少输入项 {label}')
        else:
            checked = value.strip() if isinstance(value, str) else value
            if checked in (None, '') or checked == [] or checked == {}:
                problems.append(f'缺少输入项 {label}')
        for bound, word, less in (('min', '小于最小值', True),
                                  ('max', '大于最大值', False)):
            limit = schema.get(bound)
            if limit is None:
                continue
            try:
                number = float(value)
                bound_value = float(limit)
            except (TypeError, ValueError):
                continue
            if (number < bound_value) if less else (number > bound_value):
                problems.append(f'{label} {word} {limit}')
    if unresolved_refs:
        names = '、'.join(dict.fromkeys(unresolved_refs))
        notes.append(f'本地试跑不校验 REF/LIST 引用的基础数据是否存在：{names}')
    return problems, notes


def _build_context(module, case):
    """按用例构造 ContractContext，并返回 parties / 原始字段。"""
    parties, party_fields, party_industries, name_to_role = _parse_party_specs(module, case)

    inputs = case.get('inputs') or {}
    if not isinstance(inputs, dict):
        raise LocalRunError('inputs 必须是对象')
    top_fields = case.get('fields') or {}
    if not isinstance(top_fields, dict):
        raise LocalRunError('fields 必须是对象')

    raw_fields = {role: dict(values) for role, values in party_fields.items()}
    for key, values in top_fields.items():
        if not isinstance(values, dict):
            raise LocalRunError(f'fields.{key} 必须是对象')
        if key in parties:
            role = key
        elif key in name_to_role:
            role = name_to_role[key]
        else:
            role = key
        raw_fields.setdefault(role, {}).update(values)

    fields = {}
    for key, values in raw_fields.items():
        for field, value in values.items():
            fields[(key, field)] = value

    industries = {}
    for key, value in party_industries.items():
        if key in parties:
            industries[key] = value
        elif key in name_to_role:
            industries[name_to_role[key]] = value
        else:
            industries[key] = value
    raw_industries = case.get('industries') or {}
    if isinstance(raw_industries, dict):
        for key, value in raw_industries.items():
            if key in parties:
                industries[key] = value
            elif key in name_to_role:
                industries[name_to_role[key]] = value
            else:
                industries[key] = value

    items = case.get('items') or case.get('tables') or {}
    if not isinstance(items, dict):
        raise LocalRunError('items 必须是对象，格式为表名 → {名称: 字段对象}')

    basedata = {}
    raw_basedata = case.get('basedata') or {}
    if isinstance(raw_basedata, dict):
        for table, entries in raw_basedata.items():
            if isinstance(entries, dict):
                for code, value in entries.items():
                    basedata[(table, code)] = value

    def item_provider(table):
        data = items.get(table)
        return data if isinstance(data, dict) else {}

    inputs = _enrich_live_inputs(module, inputs, items)

    raw_links = case.get('links') or {}
    if not isinstance(raw_links, dict):
        raise LocalRunError(
            'links 必须是对象，格式为 表名 → {记录名: [关系对象, ...]}')

    def links_provider(table, name, relation_key=None, direction='both'):
        grouped = raw_links.get(table) or {}
        entries = grouped.get(name) if isinstance(grouped, dict) else None
        if not isinstance(entries, list):
            return []
        out = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            if relation_key and item.get('relation') != relation_key:
                continue
            link_direction = str(item.get('direction') or 'out')
            if direction in ('out', 'in') and link_direction != direction:
                continue
            out.append(dict(item))
        return out

    # 公司基础信息（company_region / company_industry 等读取用）：
    # 产业来自 industries，区域来自 case.company_regions（role/公司名 → 区域名），
    # 未给时回退读该参与方 fields 里的 location 字段。
    raw_region_map = case.get('company_regions') or {}
    if not isinstance(raw_region_map, dict):
        raw_region_map = {}
    company_meta = {}
    for role, company in parties.items():
        region = str(raw_region_map.get(role) or raw_region_map.get(company) or '').strip()
        if not region:
            loc = (raw_fields.get(role) or {}).get('location')
            if loc in (None, ''):
                loc = (raw_fields.get(company) or {}).get('location')
            region = str(loc or '').strip()
        info = {
            'name': company,
            'industry': industries.get(role, ''),
            'region': region,
            'regions': [region] if region else [],
            'status': 'ACTIVE',
        }
        company_meta[role] = info
        if company and company != role:
            company_meta.setdefault(company, info)

    context = ContractContext(
        parties=parties,
        inputs=inputs,
        fields=fields,
        industries=industries,
        basedata=basedata,
        node_regions=case.get('node_regions') or {},
        node_cities=case.get('node_cities') or {},
        material_prices=case.get('material_prices') or {},
        item_detail_provider=item_provider,
        links_provider=links_provider,
        fiscal_year=case.get('fiscal_year'),
        company_meta=company_meta,
    )
    return context, parties, raw_fields, name_to_role


def _initial_state(case, parties, raw_fields, name_to_role):
    """公司/区域字段初值；角色优先，其次公司名；未知名字也保留（便于按公司名写效果）。"""
    company_state = {}
    for role, company in parties.items():
        merged = {}
        if company != role and isinstance(raw_fields.get(company), dict):
            merged.update(raw_fields[company])
        if isinstance(raw_fields.get(role), dict):
            merged.update(raw_fields[role])
        company_state[role] = merged
    known = set(parties) | set(name_to_role)
    for key, values in raw_fields.items():
        if key in known:
            continue
        if isinstance(values, dict):
            company_state[key] = dict(values)

    region_state = {}
    raw_regions = case.get('region_fields') or case.get('regions') or {}
    if isinstance(raw_regions, dict):
        for region, values in raw_regions.items():
            if isinstance(values, dict):
                region_state[str(region)] = dict(values)
    return company_state, region_state


def _field_type(field_types, target, field, company='') -> str:
    if not isinstance(field_types, dict):
        return ''
    direct = field_types.get(field)
    if isinstance(direct, str):
        return direct.upper()
    for key in (target, company):
        if not key:
            continue
        per_target = field_types.get(key)
        if isinstance(per_target, dict) and isinstance(per_target.get(field), str):
            return per_target[field].upper()
    return ''


def _numeric_problem(field_type: str, op: str, value, label: str):
    """服务端 ensure_numeric_effect 的本地镜像：NUMBER 字段拒绝非数字/容器（SET None 除外）。"""
    if field_type != 'NUMBER':
        return None
    if op == ops.SET and value is None:
        return None
    if isinstance(value, bool) or isinstance(value, (dict, list, tuple, set)):
        return f'{label} 是数值字段，不能写入 {type(value).__name__}'
    try:
        Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return f'{label} 是数值字段，写入值不是数字：{value!r}'
    return None


def _effect_type_problem(field_type: str, op: str, value, label: str):
    """校验效果值/增减量与目标字段类型是否匹配；不匹配返回中文错误。"""
    ft = str(field_type or '').upper()
    numeric = _numeric_problem(ft, op, value, label)
    if numeric:
        return numeric
    if op not in (ops.ADD, ops.SUB):
        return None
    base = ft.split(':', 1)[0]
    if not base or base == 'NUMBER':
        return None
    if base == 'DICT':
        if not isinstance(value, dict):
            return (f'{label} 是 DICT 字段，{op} 的值必须是对象（dict），'
                    f'实际是 {type(value).__name__}')
        return None
    if base == 'LIST':
        if not isinstance(value, list):
            return (f'{label} 是 LIST 字段，{op} 的值必须是数组（list），'
                    f'实际是 {type(value).__name__}')
        return None
    return f'{label} 是 {ft} 字段，不能使用 {op} 增减（仅 NUMBER/DICT/LIST 字段支持 ADD/SUB）'


def _resolve_target(company, parties, name_to_role, company_state):
    """把 effect.company（角色或公司名）解析成初值状态键。"""
    if company in company_state:
        return company, ''
    if company in parties:
        return company, ''
    if company in name_to_role:
        return name_to_role[company], ''
    return None, f'效果指向未知公司/角色：{company}'


def run_contract_case(module, case: dict) -> dict:
    """跑一个合同测试用例，返回可序列化结果（不写库）。"""
    case = dict(case or {})
    precheck_problems, precheck_notes = _precheck_case(module, case)
    context, parties, raw_fields, name_to_role = _build_context(module, case)
    field_types = case.get('field_types') if isinstance(case.get('field_types'), dict) else {}
    company_state, region_state = _initial_state(case, parties, raw_fields, name_to_role)
    initial_company_state = copy.deepcopy(company_state)
    initial_region_state = copy.deepcopy(region_state)

    warnings: list[str] = []
    errors: list[str] = []
    notes = [str(n) for n in (case.get('notes') or [])] + precheck_notes

    check_problems: list[str] = []
    check_error = ''
    try:
        raw_problems = module.check(context)
        if raw_problems is None:
            raw_problems = []
        if isinstance(raw_problems, str):
            warnings.append('check() 返回了字符串，约定应为问题列表；按单条问题处理')
            raw_problems = [raw_problems]
        if not isinstance(raw_problems, (list, tuple)):
            errors.append(f'check() 返回值应为 list[str]，实际是 {type(raw_problems).__name__}')
        else:
            check_problems = [str(p) for p in raw_problems]
    except Exception as exc:  # noqa: BLE001
        check_error = f'{type(exc).__name__}: {exc}'
        errors.append(f'check() 执行失败：{check_error}')

    raw_effects = []
    try:
        result = module.apply(context)
        if result is None:
            result = []
        if isinstance(result, (list, tuple)):
            raw_effects = list(result)
        else:
            errors.append(f'apply() 应返回 list[Effect]，实际是 {type(result).__name__}')
    except Exception as exc:  # noqa: BLE001
        errors.append(f'apply() 执行失败：{type(exc).__name__}: {exc}')

    effects = []
    changes = []
    missing_noted = set()
    for index, effect in enumerate(raw_effects, 1):
        target_role = ''
        company = getattr(effect, 'company', None)
        field = getattr(effect, 'field', None)
        op = getattr(effect, 'op', None)
        value = getattr(effect, 'value', None)
        region = getattr(effect, 'region', '') or ''
        effects.append({
            'index': index,
            'company': company,
            'field': field,
            'op': op,
            'value': value,
            'region': region,
        })
        if not isinstance(company, str) or not company or not isinstance(field, str) or not field:
            errors.append(f'效果 #{index} 缺少 company/field')
            continue
        if not isinstance(op, str) or op not in OPS:
            errors.append(f'效果 #{index} 非法算子：{op!r}')
            continue

        if region:
            target = f'@{region}'
            target_role = ''
            before_map = region_state.setdefault(str(region), {})
            before = before_map.get(field, 0)
            label = f'区域[{region}].{field}'
            ft = _field_type(field_types, None, field, company)
        else:
            target, target_error = _resolve_target(company, parties, name_to_role, company_state)
            if target_error:
                errors.append(f'效果 #{index}：{target_error}')
                target = company
            target_role = target
            before_map = company_state.setdefault(target, {})
            before = before_map.get(field, 0)
            if field not in before_map and (target, field) not in missing_noted:
                missing_noted.add((target, field))
                warnings.append(
                    f'字段 {company}.{field} 未在 fields 中给初值，按 0 计算；与平台缺值口径一致')
            label = f'{company}.{field}'
            ft = _field_type(field_types, target, field, company)

        if ft:
            problem = _effect_type_problem(ft, op, value, label)
            if problem:
                errors.append(f'效果 #{index}：{problem}')
                continue
        elif not region and op in (ops.ADD, ops.SUB):
            warnings.append(
                f'效果 #{index}：未声明字段 {label} 的类型（field_types），'
                f'无法校验 {op} 增减值类型')

        try:
            after = ops.apply(before, op, value)
        except Exception as exc:  # noqa: BLE001
            errors.append(f'效果 #{index} 模拟落账失败：{type(exc).__name__}: {exc}')
            continue
        before_map[field] = after
        changes.append({
            'index': index,
            'company': company,
            'role': target_role,
            'region': region,
            'field': field,
            'op': op,
            'value': value,
            'before': before,
            'after': after,
        })

    final_company_state = copy.deepcopy(company_state)
    final_region_state = copy.deepcopy(region_state)
    return {
        'caseName': str(case.get('name') or '未命名用例'),
        'parties': parties,
        'inputs': context._inputs,
        'fieldTypes': field_types,
        'initialFields': {
            name: values for name, values in initial_company_state.items() if values
        },
        'initialRegionFields': {
            region: values for region, values in initial_region_state.items() if values
        },
        'finalFields': {
            name: values for name, values in final_company_state.items() if values
        },
        'finalRegionFields': {
            region: values for region, values in final_region_state.items() if values
        },
        'precheck': {
            'passed': not precheck_problems,
            'problems': precheck_problems,
        },
        'check': {
            'passed': bool(not check_problems and not check_error),
            'problems': check_problems,
            'error': check_error,
        },
        'effects': effects,
        'changes': changes,
        'warnings': warnings,
        'errors': errors,
        'notes': notes,
    }


def run_plugin_cases(plugin_path, case_path=None):
    """加载插件并运行用例，返回 (module, results)。"""
    module = load_plugin_local(plugin_path)
    if case_path:
        cases = _read_case_file(case_path)
    else:
        cases = [_default_case(module)]
    results = []
    for case in cases:
        results.append(run_contract_case(module, case))
    return module, results


def run_case_file(plugin_path, case_path=None) -> list[dict]:
    """加载插件并按用例文件运行；无 --case 时用自动生成的占位用例。"""
    return run_plugin_cases(plugin_path, case_path)[1]


def format_result(result: dict) -> list[str]:
    lines = [f"=== 用例：{result['caseName']} ==="]
    for note in result.get('notes') or []:
        lines.append(f'说明：{note}')

    def add_field_block(title, values):
        if values:
            lines.append(f'    {title}：')
            for field, value in values.items():
                lines.append(f'      {field} = {_text(value)}')
        else:
            lines.append(f'    {title}：无')

    parties = result.get('parties') or {}
    initial_fields = result.get('initialFields') or {}
    final_fields = result.get('finalFields') or {}
    lines.append('参与方模拟：')
    if parties:
        for role, company in parties.items():
            lines.append(f'  {role} = {company}')
            add_field_block('字段初值', initial_fields.get(role) or {})
            add_field_block('字段终值', final_fields.get(role) or {})
    else:
        lines.append('  无')

    other_names = [
        name for name in list(initial_fields) + list(final_fields)
        if name not in parties
    ]
    # 去重并保持出现顺序
    other_names = list(dict.fromkeys(other_names))
    if other_names:
        lines.append('其他对象模拟：')
        for name in other_names:
            lines.append(f'  {name}')
            add_field_block('字段初值', initial_fields.get(name) or {})
            add_field_block('字段终值', final_fields.get(name) or {})

    inputs = result.get('inputs') or {}
    if inputs:
        lines.append('输入项：')
        for key, value in inputs.items():
            lines.append(f'  {key} = {_text(value)}')
    else:
        lines.append('输入项：无')

    initial_regions = result.get('initialRegionFields') or {}
    final_regions = result.get('finalRegionFields') or {}
    region_names = list(dict.fromkeys(list(initial_regions) + list(final_regions)))
    if region_names:
        lines.append('区域字段模拟：')
        for region in region_names:
            lines.append(f'  区域 {region}')
            add_field_block('字段初值', initial_regions.get(region) or {})
            add_field_block('字段终值', final_regions.get(region) or {})

    field_types = result.get('fieldTypes') or {}
    if field_types:
        lines.append('字段类型：')
        for key, value in field_types.items():
            if isinstance(value, dict):
                for field, field_type in value.items():
                    lines.append(f'  {key}.{field} = {field_type}')
            else:
                lines.append(f'  {key} = {value}')

    precheck = result.get('precheck')
    if isinstance(precheck, dict):
        problems = precheck.get('problems') or []
        if problems:
            lines.append(f'提交前校验：未通过，共 {len(problems)} 个问题：')
            for index, problem in enumerate(problems, 1):
                lines.append(f'  {index}. {problem}')
        else:
            lines.append('提交前校验：通过，共 0 个问题')

    check = result.get('check') or {}
    if check.get('error'):
        lines.append(f"check：执行失败：{check['error']}")
    elif check.get('problems'):
        lines.append(f"check：未通过，共 {len(check['problems'])} 个问题：")
        for index, problem in enumerate(check['problems'], 1):
            lines.append(f'  {index}. {problem}')
    else:
        lines.append('check：通过，共 0 个问题')

    effects = result.get('effects') or []
    lines.append(f'apply：共 {len(effects)} 个效果')
    for effect in effects:
        parts = [f"公司/角色 {effect.get('company')}"]
        if effect.get('region'):
            parts.append(f"区域 {effect.get('region')}")
        parts.extend([
            f"字段 {effect.get('field')}",
            f"操作 {effect.get('op')}",
            f"值 {_text(effect.get('value'))}",
        ])
        lines.append(f"  {effect.get('index')}. " + '，'.join(parts))

    changes = result.get('changes') or []
    if changes:
        lines.append(f'落账预览：共 {len(changes)} 处字段变化')
        for change in changes:
            if change.get('region'):
                label = (
                    f"区域 {change.get('region')}，公司/角色 {change.get('company')}"
                    f"，字段 {change.get('field')}"
                )
            else:
                label = f"{change.get('company')}.{change.get('field')}"
            lines.append(
                f"  {change.get('index')}. {label}：{_text(change.get('before'))}"
                f" → {_text(change.get('after'))}")
    else:
        lines.append('落账预览：无字段变化')

    warnings = result.get('warnings') or []
    if warnings:
        lines.append(f'警告：共 {len(warnings)} 条')
        for index, warning in enumerate(warnings, 1):
            lines.append(f'  {index}. {warning}')
    else:
        lines.append('警告：共 0 条')
    errors = result.get('errors') or []
    if errors:
        lines.append(f'错误：共 {len(errors)} 条')
        for index, error in enumerate(errors, 1):
            lines.append(f'  {index}. {error}')
    else:
        lines.append('错误：共 0 条')
    return lines


def format_results(results: list[dict]) -> str:
    chunks = [format_result(result) for result in results]
    return '\n\n'.join('\n'.join(chunk) for chunk in chunks)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m bcm_plugin_sdk run',
        description='本地试跑合同插件 check/apply，不需要 Django 和数据库',
    )
    parser.add_argument('plugin', help='合同插件 .py 文件')
    parser.add_argument('--case', '-c', help='测试用例 JSON，单个对象或 {"cases": [...]} 批量')
    parser.add_argument('--json', action='store_true', help='输出 JSON 结果')
    parser.add_argument('--strict', action='store_true',
                        help='check 未通过或存在警告时返回非 0；errors 始终返回非 0')
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        module, results = run_plugin_cases(args.plugin, args.case)
    except LocalRunError as exc:
        print(f'错误：{exc}', file=sys.stderr)
        return 2

    plugin_key = getattr(module, 'CONTRACT_KEY', '')
    plugin_name = getattr(module, 'CONTRACT_NAME', '')
    if args.json:
        print(json.dumps(
            {
                'plugin': str(args.plugin),
                'pluginKey': plugin_key,
                'pluginName': plugin_name,
                'cases': results,
            },
            ensure_ascii=False, indent=2, default=_to_jsonable,
        ))
    else:
        print(f'插件文件：{args.plugin}')
        print(f'合同类型：{plugin_name}，key={plugin_key}')
        print(f'用例文件：{args.case or "未提供，使用自动生成的占位输入"}')
        print(f'用例数量：{len(results)}')
        print('试跑方式：执行插件代码 check/apply 并模拟落账，不写入数据库')
        print()
        print(format_results(results))

    if any(result['errors'] for result in results):
        return 1
    if any((result.get('precheck') or {}).get('problems') for result in results):
        return 1
    if args.strict and any(
        not result['check']['passed'] or result['warnings'] for result in results
    ):
        return 1
    return 0
