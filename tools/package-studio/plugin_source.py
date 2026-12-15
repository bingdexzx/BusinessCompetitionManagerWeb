"""从插件源码解析出可视化构建器需要的 spec（不执行插件代码）。

支持两种写法：
1. 纯 dict/list 字面量（工坊自己生成的风格）；
2. bcm_plugin_sdk 的构造函数（``party_role(...)`` / ``number_field(...)`` /
   ``industry_number_field(...)`` 等，模板与示例常见）。
解析不了的动态表达式会抛 :class:`PluginParseError`，由调用方提示用户改用代码编辑器。
"""

from __future__ import annotations

import ast


class PluginParseError(Exception):
    """源码不是可视化可编辑的形状（含动态表达式等）。"""


# ---------------------------------------------------------------- 字面量求值


def _const(node):
    """常量表达式 → Python 值（只支持字面量/负号/加减乘除少量组合）。"""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_value(node.operand)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd):
        return +_value(node.operand)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        left, right = _value(node.left), _value(node.right)
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return {
                ast.Add: lambda a, b: a + b,
                ast.Sub: lambda a, b: a - b,
                ast.Mult: lambda a, b: a * b,
                ast.Div: lambda a, b: a / b,
            }[type(node.op)](left, right)
    raise PluginParseError(f'不支持的表达式：{ast.dump(node)[:60]}')


def _bind(names: tuple[str, ...], args: list, kwargs: dict) -> dict:
    if len(args) > len(names):
        raise PluginParseError(f'构造函数参数过多：{names}')
    bound = dict(zip(names, args, strict=False))
    for key, value in kwargs.items():
        if key not in names:
            raise PluginParseError(f'未知参数：{key}')
        bound[key] = value
    return bound


def _helper_party_role(args, kwargs):
    bound = _bind(('role', 'label', 'optional'), args, kwargs)
    role = {'role': bound.get('role'), 'label': bound.get('label')}
    if bound.get('optional'):
        role['optional'] = True
    return role


def _helper_number_field(args, kwargs):
    bound = _bind(('key', 'label', 'min', 'max', 'optional'), args, kwargs)
    field = {'key': bound.get('key'), 'label': bound.get('label'), 'type': 'NUMBER'}
    _add_bounds(field, bound)
    return field


def _helper_text_field(args, kwargs):
    bound = _bind(('key', 'label', 'optional'), args, kwargs)
    field = {'key': bound.get('key'), 'label': bound.get('label'), 'type': 'TEXT'}
    _add_optional(field, bound)
    return field


def _helper_bool_field(args, kwargs):
    bound = _bind(('key', 'label', 'optional'), args, kwargs)
    field = {'key': bound.get('key'), 'label': bound.get('label'), 'type': 'BOOLEAN'}
    _add_optional(field, bound)
    return field


def _helper_ref_field(args, kwargs):
    bound = _bind(('key', 'label', 'table', 'optional'), args, kwargs)
    field = {'key': bound.get('key'), 'label': bound.get('label'),
             'type': f'REF:{bound.get("table") or ""}'}
    _add_optional(field, bound)
    return field


def _helper_list_sub_field(args, kwargs):
    bound = _bind(('key', 'label', 'min', 'max'), args, kwargs)
    sub = {'key': bound.get('key'), 'label': bound.get('label'), 'type': 'NUMBER'}
    _add_bounds(sub, bound)
    return sub


def _helper_list_field(args, kwargs):
    bound = _bind(('key', 'label', 'table', 'item_label', 'fields', 'optional'), args, kwargs)
    field = {'key': bound.get('key'), 'label': bound.get('label'),
             'type': f'LIST:{bound.get("table") or ""}',
             'itemLabel': bound.get('item_label') or bound.get('label')}
    subs = bound.get('fields') or []
    if subs:
        field['fields'] = [dict(item) for item in subs]
    _add_optional(field, bound)
    return field


def _helper_industry_field(args, kwargs):
    bound = _bind(('key', 'name', 'type', 'table', 'default', 'formula', 'group',
                   'timer_enabled', 'timer_trigger', 'timer_op', 'timer_value',
                   'timer_value_field'),
                  args, kwargs)
    field = {
        'key': bound.get('key'), 'name': bound.get('name'),
        'type': str(bound.get('type') or 'NUMBER').upper(),
        'table': str(bound.get('table') or 'entity').lower(),
    }
    default = bound.get('default')
    if default is not None:
        field['default'] = default
    formula = str(bound.get('formula') or '').strip()
    if formula:
        field['formula'] = formula
    group = str(bound.get('group') or '').strip()
    if group:
        field['group'] = group
    source_field = str(bound.get('timer_value_field') or '').strip()
    timer_enabled = bool(bound.get('timer_enabled') or bound.get('timer_op')
                         or bound.get('timer_value') is not None or source_field)
    if timer_enabled:
        field['timerEnabled'] = True
        field['timerTrigger'] = str(bound.get('timer_trigger') or 'FY_START').upper()
        if bound.get('timer_op'):
            field['timerOp'] = str(bound.get('timer_op')).upper()
        if bound.get('timer_value') is not None:
            field['timerValue'] = bound.get('timer_value')
        if source_field:
            field['timerValueField'] = source_field
    return field


def _helper_industry_number_field(args, kwargs):
    bound = _bind(('key', 'name', 'table', 'default', 'group', 'timer_enabled',
                   'timer_trigger', 'timer_op', 'timer_value',
                   'timer_value_field'), args, kwargs)
    return _helper_industry_field([], {
        'key': bound.get('key'), 'name': bound.get('name'), 'type': 'NUMBER',
        'table': bound.get('table') or 'entity',
        'default': 0 if bound.get('default') is None else bound.get('default'),
        'group': bound.get('group') or '', 'timer_enabled': bound.get('timer_enabled'),
        'timer_trigger': bound.get('timer_trigger') or 'FY_START',
        'timer_op': bound.get('timer_op') or '',
        'timer_value': bound.get('timer_value'),
        'timer_value_field': bound.get('timer_value_field') or ''})


def _helper_industry_text_field(args, kwargs):
    bound = _bind(('key', 'name', 'table', 'default', 'group', 'timer_enabled',
                   'timer_trigger', 'timer_op', 'timer_value',
                   'timer_value_field'), args, kwargs)
    return _helper_industry_field([], {
        'key': bound.get('key'), 'name': bound.get('name'), 'type': 'TEXT',
        'table': bound.get('table') or 'entity',
        'default': '' if bound.get('default') is None else bound.get('default'),
        'group': bound.get('group') or '', 'timer_enabled': bound.get('timer_enabled'),
        'timer_trigger': bound.get('timer_trigger') or 'FY_START',
        'timer_op': bound.get('timer_op') or '',
        'timer_value': bound.get('timer_value'),
        'timer_value_field': bound.get('timer_value_field') or ''})


def _helper_industry_bool_field(args, kwargs):
    bound = _bind(('key', 'name', 'table', 'default', 'group', 'timer_enabled',
                   'timer_trigger', 'timer_op', 'timer_value',
                   'timer_value_field'), args, kwargs)
    return _helper_industry_field([], {
        'key': bound.get('key'), 'name': bound.get('name'), 'type': 'BOOL',
        'table': bound.get('table') or 'entity',
        'default': False if bound.get('default') is None else bound.get('default'),
        'group': bound.get('group') or '', 'timer_enabled': bound.get('timer_enabled'),
        'timer_trigger': bound.get('timer_trigger') or 'FY_START',
        'timer_op': bound.get('timer_op') or '',
        'timer_value': bound.get('timer_value'),
        'timer_value_field': bound.get('timer_value_field') or ''})


HELPERS = {
    'party_role': _helper_party_role,
    'number_field': _helper_number_field,
    'text_field': _helper_text_field,
    'bool_field': _helper_bool_field,
    'ref_field': _helper_ref_field,
    'list_field': _helper_list_field,
    'list_sub_field': _helper_list_sub_field,
    'industry_field': _helper_industry_field,
    'industry_number_field': _helper_industry_number_field,
    'industry_text_field': _helper_industry_text_field,
    'industry_bool_field': _helper_industry_bool_field,
}


def _add_optional(field: dict, bound: dict) -> None:
    if bound.get('optional'):
        field['optional'] = True


def _add_bounds(field: dict, bound: dict) -> None:
    for bound_key, field_key in (('min', 'min'), ('max', 'max')):
        value = bound.get(bound_key)
        if value is not None:
            field[field_key] = value
    _add_optional(field, bound)


def _value(node):
    """常量或构造函数调用 → Python 值。"""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        helper = HELPERS.get(name)
        if helper is None:
            raise PluginParseError(f'不支持的构造函数：{name}()')
        args = [_value(arg) for arg in node.args]
        kwargs = {kw.arg: _value(kw.value) for kw in node.keywords if kw.arg}
        return helper(args, kwargs)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        raise PluginParseError(f'不支持的调用：{ast.dump(node.func)[:40]}')
    if isinstance(node, ast.Dict):
        result = {}
        for key_node, value_node in zip(node.keys, node.values, strict=False):
            if key_node is None:  # **spread
                raise PluginParseError('不支持 ** 展开')
            result[_value(key_node)] = _value(value_node)
        return result
    if isinstance(node, ast.List):
        return [_value(item) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return [_value(item) for item in node.elts]
    if isinstance(node, ast.Set):
        return [_value(item) for item in node.elts]
    return _const(node)


# ---------------------------------------------------------------- 模块常量


NEEDED_CONSTANTS = {
    'CONTRACT_KEY', 'CONTRACT_NAME', 'PARTY_ROLES', 'INPUT_SCHEMA',
    'INDUSTRY_KEY', 'INDUSTRY_NAME', 'FIELDS',
}


def _top_level_source(tree: ast.Module, source: str) -> tuple[dict, str | None]:
    """返回 (模块常量, initial_values 的原始源码或 None)。

    只关心构建器需要的几个常量：其它模块级赋值（logger、路径、动态配置…）看不懂就跳过，
    避免一个 ``X = Path(__file__)`` 让整个插件无法可视化编辑。
    """
    values: dict = {}
    raw_initial = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        else:
            targets = []
            if isinstance(node, ast.FunctionDef) and node.name == 'initial_values':
                segment = ast.get_source_segment(source, node)
                if segment:
                    try:
                        values['__initial_values__'] = _initial_values_dict(node)
                    except PluginParseError:
                        raw_initial = segment
            continue
        if not targets:
            continue
        try:
            value = _value(node.value) if node.value is not None else None
        except PluginParseError:
            if any(target in NEEDED_CONSTANTS for target in targets):
                raise PluginParseError(
                    f'{targets[0]} 不是字面量/支持的构造函数，无法可视化编辑') from None
            continue
        for target in targets:
            values[target] = value
    return values, raw_initial


def _initial_values_dict(node: ast.FunctionDef) -> dict:
    """``initial_values()`` 里若只有一个 return {字面量} 就解析出来。"""
    body = [stmt for stmt in node.body if not isinstance(stmt, ast.Expr)]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        raise PluginParseError('initial_values() 不是简单的 return {...}')
    result = _value(body[0].value)
    if not isinstance(result, dict):
        raise PluginParseError('initial_values() 返回的不是 dict')
    return result


# ---------------------------------------------------------------- 对外接口


def _normalize_contract(roles, fields) -> tuple[list[dict], list[dict]]:
    clean_roles = []
    for role in roles or []:
        if not isinstance(role, dict) or not role.get('role'):
            raise PluginParseError('PARTY_ROLES 每项必须含 role/label')
        item = {'role': str(role['role']), 'label': str(role.get('label') or role['role'])}
        if role.get('optional'):
            item['optional'] = True
        clean_roles.append(item)
    clean_fields = []
    for field in fields or []:
        if not isinstance(field, dict) or not field.get('key'):
            raise PluginParseError('INPUT_SCHEMA 每项必须含 key/label/type')
        raw_type = str(field.get('type') or 'NUMBER').strip()
        head, _, suffix = raw_type.partition(':')
        head = head.strip().upper() or 'NUMBER'
        if suffix:
            item_type = f'{head}:{suffix.strip().lower()}'
        else:
            item_type = head
        item = {
            'key': str(field['key']),
            'label': str(field.get('label') or field['key']),
            'type': item_type,
        }
        if item['type'].startswith('LIST'):
            item['itemLabel'] = field.get('itemLabel') or item['label']
            subs = []
            for sub in field.get('fields') or []:
                if not isinstance(sub, dict) or not sub.get('key'):
                    continue
                clean = {'key': str(sub['key']), 'label': str(sub.get('label') or sub['key']),
                         'type': 'NUMBER'}
                for bound in ('min', 'max'):
                    if sub.get(bound) is not None:
                        clean[bound] = sub[bound]
                subs.append(clean)
            if subs:
                item['fields'] = subs
        for bound in ('min', 'max'):
            if field.get(bound) is not None and not item['type'].startswith('LIST'):
                item[bound] = field[bound]
        if field.get('optional'):
            item['optional'] = True
        clean_fields.append(item)
    return clean_roles, clean_fields


def _normalize_industry(fields) -> list[dict]:
    clean = []
    for field in fields or []:
        if not isinstance(field, dict) or not field.get('key'):
            raise PluginParseError('FIELDS 每项必须含 key/name')
        item = {
            'key': str(field['key']),
            'name': str(field.get('name') or field['key']),
            'type': str(field.get('type') or 'NUMBER').upper(),
            'table': str(field.get('table') or 'entity').lower(),
        }
        if field.get('default') is not None:
            item['default'] = field['default']
        if str(field.get('formula') or '').strip():
            item['formula'] = str(field['formula']).strip()
        if str(field.get('group') or '').strip():
            item['group'] = str(field['group']).strip()
        if field.get('timerEnabled'):
            item['timerEnabled'] = True
            item['timerTrigger'] = str(field.get('timerTrigger') or 'FY_START').upper()
            if str(field.get('timerOp') or '').strip():
                item['timerOp'] = str(field.get('timerOp')).upper()
            if 'timerValue' in field and field.get('timerValue') is not None:
                item['timerValue'] = field['timerValue']
            if str(field.get('timerValueField') or '').strip():
                item['timerValueField'] = str(field['timerValueField']).strip()
        clean.append(item)
    return clean


def parse_plugin_source(source: str, kind: str) -> dict:
    """解析插件源码 → 构建器 spec。失败抛 :class:`PluginParseError`。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise PluginParseError(f'源码语法错误：{exc}') from exc
    values, raw_initial = _top_level_source(tree, source)
    if kind == 'CONTRACT':
        key = str(values.get('CONTRACT_KEY') or '')
        name = str(values.get('CONTRACT_NAME') or key)
        roles, fields = _normalize_contract(
            values.get('PARTY_ROLES') or [], values.get('INPUT_SCHEMA') or [])
        region = values.get('MATERIAL_REGION')
        material_region = None
        if isinstance(region, dict) and region.get('party') and region.get('field'):
            material_region = {'party': str(region['party']),
                               'field': str(region['field'])}
        return {'key': key, 'name': name, 'roles': roles, 'fields': fields,
                'initial': None, 'raw_initial': None,
                'material_region': material_region}
    key = str(values.get('INDUSTRY_KEY') or '')
    name = str(values.get('INDUSTRY_NAME') or key)
    fields = _normalize_industry(values.get('FIELDS') or [])
    initial = values.get('__initial_values__')
    return {'key': key, 'name': name, 'fields': fields,
            'initial': initial if isinstance(initial, dict) else None,
            'raw_initial': raw_initial}
