"""产业字段迁移服务（插件定义字段/公式/数据类型/初始值；字段变化只迁本比赛库）。

- 插件 ``FIELDS`` → ``industry_fields``（字段级迁移：新增/更新定义、回填默认值）；
- 每次定义变化写**字段日志 SCHEMA_CHANGE**（值变更 + 结构变更都记）；
- ``initial_values()`` 为公司初始化字段值（公司建档时调用）；
- 公式重算：``evaluate_formula`` / ``recompute_company_fields``。
"""

import ast
import json
import logging
import math

from apps.competition.fieldlogs.models import FieldLog
from apps.competition.industries.models import CompanyFieldValue, IndustryField

logger = logging.getLogger('gipfel.formula')

TYPE_MAP = {
    'NUMBER': IndustryField.FieldType.NUMBER,
    'TEXT': IndustryField.FieldType.TEXT,
    'BOOL': IndustryField.FieldType.BOOL,
    'BOOLEAN': IndustryField.FieldType.BOOL,
    'REF': IndustryField.FieldType.REF,
    'DATE': IndustryField.FieldType.DATE,
    'DICT': IndustryField.FieldType.DICT,
    'DICTIONARY': IndustryField.FieldType.DICT,
    'LIST': IndustryField.FieldType.LIST,
}
TABLE_MAP = {
    'entity': IndustryField.DataTable.ENTITY,
    'finance': IndustryField.DataTable.FINANCE,
}


def _normalize_default(field_type, default):
    """字典/列表默认值统一存原生 JSON（插件写成 JSON 文本也接受）。"""
    if default is None:
        return None
    if field_type == IndustryField.FieldType.DICT:
        if isinstance(default, str):
            try:
                value = json.loads(default)
            except ValueError:
                return {}
            return value if isinstance(value, dict) else {}
        return default if isinstance(default, dict) else {}
    if field_type == IndustryField.FieldType.LIST:
        if isinstance(default, str):
            try:
                value = json.loads(default)
            except ValueError:
                return []
            return value if isinstance(value, list) else []
        return default if isinstance(default, list) else []
    return default


TIMER_OPS = {'SET', 'ADD', 'SUB'}
TIMER_TRIGGERS = {'FY_START', 'FY_END'}
TIMER_ADD_SUB_TYPES = {'NUMBER', 'DICT', 'LIST'}


def _field_defaults(spec: dict, plugin_key: str, plugin_version: str) -> dict:
    formula = spec.get('formula') or ''
    # 插件可给字段指定展示分组（如「资产负债」「现金流」）；未指定则不设 group
    group = (spec.get('group') or '').strip()
    field_type = TYPE_MAP.get(spec.get('type'), IndustryField.FieldType.NUMBER)
    timer_op = str(spec.get('timerOp') or '').strip().upper()
    if timer_op not in TIMER_OPS:
        timer_op = ''
    timer_value_field = spec.get('timerValueField')
    timer_value = spec.get('timerValue')
    if timer_value_field is not None and not isinstance(timer_value_field, str):
        # 非字符串引用字段视为非法配置，清掉固定值让运行时同样忽略
        timer_value = None
    timer_value_field = (timer_value_field.strip()
                         if isinstance(timer_value_field, str) else '')
    return {
        'name': spec.get('name') or spec['key'],
        'field_type': field_type,
        'default_value': _normalize_default(field_type, spec.get('default')),
        'formula': formula,
        'data_table': TABLE_MAP.get(spec.get('table'), IndustryField.DataTable.ENTITY),
        'is_calculated': bool(spec.get('isCalculated')) or bool(formula),
        'timer_enabled': bool(spec.get('timerEnabled')),
        'timer_trigger': str(spec.get('timerTrigger') or '').strip().upper(),
        'timer_op': timer_op,
        'timer_value': timer_value,
        'timer_value_field': timer_value_field,
        'meta': {'group': group} if group else {},
        # 产业隔离：一个字段定义只属于导入它的产业。
        'industry_key': plugin_key,
        'industry_keys': [plugin_key] if plugin_key else [],
        'plugin_key': plugin_key,
        'plugin_version': plugin_version,
    }


def _timer_type(field_type) -> str:
    value = str(field_type or 'NUMBER').upper()
    return 'BOOL' if value in ('BOOL', 'BOOLEAN') else value


def _timer_value_problem(field_type, op: str, value) -> str:
    ft = _timer_type(field_type)
    if value is None:
        return '未配置定时值'
    if ft == 'NUMBER':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return '定时值必须是有限数字'
        try:
            finite = math.isfinite(float(value))
        except (OverflowError, ValueError):
            finite = False
        if not finite:
            return '定时值必须是有限数字'
    elif ft == 'BOOL':
        if not isinstance(value, bool):
            return '定时值必须是布尔值'
    elif ft == 'TEXT':
        if not isinstance(value, str):
            return '定时值必须是文本'
    elif ft == 'DICT':
        if not isinstance(value, dict):
            return '定时值必须是字典'
    elif ft == 'LIST':
        if not isinstance(value, list):
            return '定时值必须是列表'
    elif ft in ('REF', 'DATE'):
        if not isinstance(value, str):
            return '定时值必须是文本'
    else:
        return f'字段类型 {ft} 不支持财年定时器'
    if op in ('ADD', 'SUB') and ft not in TIMER_ADD_SUB_TYPES:
        return f'{ft} 字段不支持 {op} 定时操作'
    return ''


def timer_config_problem(field_type, *, enabled: bool, trigger, op, value,
                         value_field=None, has_formula: bool = False) -> str:
    """财年定时器配置问题；空字符串表示配置有效。"""
    if not enabled:
        return ''
    if has_formula:
        return '财年定时器字段不能同时配置公式（公式会实时重算并覆盖定时器）'
    if str(trigger or '').upper() not in TIMER_TRIGGERS:
        return '启用了财年定时器但未配置合法触发时机（FY_START/FY_END）'
    op_text = str(op or '').strip().upper()
    if op_text not in TIMER_OPS:
        return ('启用了财年定时器但未配置定时操作（SET/ADD/SUB）'
                if not op_text else f'定时器操作非法：{op}')
    value_type = _timer_type(field_type)
    if op_text in ('ADD', 'SUB') and value_type not in TIMER_ADD_SUB_TYPES:
        return f'{value_type} 字段不支持 {op_text} 定时操作'
    if value_field is not None and not isinstance(value_field, str):
        return '财年定时器引用字段必须是字段键文本'
    if str(value_field or '').strip():
        return ''
    return _timer_value_problem(field_type, op_text, value)


def timer_reference_problem(*, field_key, field_type, value_field,
                            field_types: dict | None = None) -> str:
    """财年定时器引用字段的配置问题；空字符串表示无需处理或配置有效。"""
    if value_field is None or not isinstance(value_field, str):
        return ''
    source_key = value_field.strip()
    if not source_key:
        return ''
    if source_key == str(field_key or '').strip():
        return '财年定时器不能引用自身'
    if field_types is None:
        return ''
    source_type = field_types.get(source_key)
    if source_type is None:
        return f'财年定时器引用了未定义的字段：{source_key}'
    if _timer_type(field_type) != _timer_type(source_type):
        return f'财年定时器引用字段 {source_key} 的类型必须与目标字段一致'
    return ''


def timer_spec_problem(spec: dict, *, field_types: dict | None = None) -> str:
    """插件 FIELDS 项（dict）的财年定时器配置问题。"""
    value_field = spec.get('timerValueField')
    problem = timer_config_problem(
        spec.get('type'), enabled=bool(spec.get('timerEnabled')),
        trigger=spec.get('timerTrigger'), op=spec.get('timerOp'),
        value=spec.get('timerValue'), value_field=value_field,
        has_formula=bool(str(spec.get('formula') or '').strip()),
    )
    if problem or field_types is None:
        return problem
    return timer_reference_problem(
        field_key=spec.get('key'), field_type=spec.get('type'),
        value_field=value_field, field_types=field_types)


def timer_field_problem(field: IndustryField, *, field_types: dict | None = None) -> str:
    """数据库字段定义的财年定时器配置问题。"""
    problem = timer_config_problem(
        field.field_type, enabled=bool(field.timer_enabled),
        trigger=field.timer_trigger, op=field.timer_op,
        value=field.timer_value, value_field=field.timer_value_field,
        has_formula=bool(field.is_calculated or field.formula),
    )
    if problem or field_types is None:
        return problem
    return timer_reference_problem(
        field_key=field.field_key, field_type=field.field_type,
        value_field=field.timer_value_field, field_types=field_types)


# 「所在地」字段键：区域总览按「公司所在地 == 该区域下的地图节点名」把公司归入区域
LOCATION_FIELD_KEY = 'location'


def ensure_location_field(*, plugin_key='', plugin_version='', operator=None):
    """确保该产业存在「所在地」字段（``industry_key + field_key=location``）。

    产业插件字段迁移时补建，否则区域总览的「区域内公司」匹配不到公司（数据框选不了公司）。
    插件自己定义了 ``location`` 时不覆盖；产业隔离后每个产业各有一份定义。
    """
    if plugin_key and IndustryField.objects.filter(
            industry_key=plugin_key, field_key=LOCATION_FIELD_KEY).exists():
        return None
    if not plugin_key and IndustryField.objects.filter(
            field_key=LOCATION_FIELD_KEY).exists():
        return None
    field = IndustryField.objects.create(
        field_key=LOCATION_FIELD_KEY,
        name='所在地',
        field_type=IndustryField.FieldType.TEXT,
        data_table=IndustryField.DataTable.ENTITY,
        industry_key=plugin_key,
        industry_keys=[plugin_key] if plugin_key else [],
        plugin_key=plugin_key,
        plugin_version=plugin_version,
        meta={'isLocation': True},
    )
    FieldLog.objects.create(
        company=None,
        field_key=LOCATION_FIELD_KEY,
        data_table=IndustryField.DataTable.ENTITY,
        event=FieldLog.Event.SCHEMA_CHANGE,
        op='MIGRATE',
        before_raw=None,
        after_raw={'key': LOCATION_FIELD_KEY, 'name': '所在地',
                   'type': IndustryField.FieldType.TEXT, 'isLocation': True},
        source=FieldLog.Source.SCHEMA_MIGRATE,
        operator_id=getattr(operator, 'id', None),
        operator_username=getattr(operator, 'username', ''),
    )
    return field


def apply_industry_fields(specs, *, plugin_key, plugin_version, operator=None):
    """把产业插件 FIELDS 同步到本比赛库（须在比赛上下文中）。

    字段按 ``(industry_key, field_key)`` 定位：不同产业的同名键互不覆盖。
    """
    added = updated = 0
    for spec in specs:
        key = spec.get('key')
        if not key:
            continue
        defaults = _field_defaults(spec, plugin_key, plugin_version)
        existing = IndustryField.objects.filter(
            industry_key=plugin_key, field_key=key).first()
        obj, created = IndustryField.objects.update_or_create(
            industry_key=plugin_key, field_key=key, defaults=defaults)
        if created:
            added += 1
            before = None
        else:
            updated += 1
            before = {'name': existing.name, 'type': existing.field_type}
        FieldLog.objects.create(
            company=None,
            field_key=key,
            data_table=defaults['data_table'],
            event=FieldLog.Event.SCHEMA_CHANGE,
            op='MIGRATE',
            before_raw=before,
            after_raw={'key': key, **{k: v for k, v in defaults.items() if k != 'default_value'},
                       'default': defaults['default_value']},
            source=FieldLog.Source.SCHEMA_MIGRATE,
            operator_id=getattr(operator, 'id', None),
            operator_username=getattr(operator, 'username', ''),
        )
    # 产业建好后必有「所在地」字段，区域总览据此把公司归入区域
    ensure_location_field(
        plugin_key=plugin_key, plugin_version=plugin_version, operator=operator)
    # 公式循环检测（导入即拒绝计算，不写进派生值）
    cycles = flag_formula_cycles()
    return {
        'industryKey': plugin_key, 'added': added, 'updated': updated,
        'total': len(specs), 'formulaCycles': cycles,
    }


def shared_field_visible_to(field, industry: str) -> bool:
    """共享字段（industry_key=''）对某产业公司是否可见——与 company_industry_field_map
    的判定保持同一份逻辑：industry_keys 列表优先，其次 plugin_key 空或匹配。"""
    keys = [str(k) for k in (field.industry_keys or []) if k]
    if keys:
        return industry in keys
    plugin_key = str(field.plugin_key or '').strip()
    return not plugin_key or plugin_key == industry


def company_industry_field_map(company, queryset=None) -> dict:
    """当前公司可见的字段定义：仅当前产业定义，空归属旧字段作兼容兜底。"""
    fields = (queryset if queryset is not None else IndustryField.objects.all())
    fields = fields.order_by('id') if hasattr(fields, 'order_by') else list(fields)
    owner = str(getattr(company, 'industry_key', '') or '')
    chosen = {}
    if owner:
        for field in fields:
            if str(field.industry_key or '') == owner:
                chosen[field.field_key] = field
        for field in fields:
            if (field.industry_key or '').strip():
                continue
            if shared_field_visible_to(field, owner):
                chosen.setdefault(field.field_key, field)
    else:
        # 未分配产业的历史公司：保留旧行为，空归属优先，其次按 ID 取一个。
        for field in fields:
            if not (field.industry_key or '').strip():
                chosen.setdefault(field.field_key, field)
        for field in fields:
            chosen.setdefault(field.field_key, field)
    return chosen


def initialize_company_values(company, initial: dict, *, fiscal_year=None):
    """给公司回填初始值；财务字段落在当前财年行，实体字段仍写无财年行。

    公式字段不写初始值（由重算生成）；回填完成后立即重算公式字段，
    调用方无需再手动触发（重算幂等，重复调用无副作用）。
    """
    initial = initial or {}
    definitions = company_industry_field_map(
        company, IndustryField.objects.filter(field_key__in=initial.keys()))
    created = 0
    for key, value in initial.items():
        definition = definitions.get(key)
        if definition is not None and definition.is_calculated:
            continue
        target_fy = (
            fiscal_year
            if definition is not None
            and definition.data_table == IndustryField.DataTable.FINANCE
            else None
        )
        _, was_created = CompanyFieldValue.objects.get_or_create(
            company=company, field_key=key, fiscal_year=target_fy,
            defaults={'value': value, 'version': 1},
        )
        if was_created:
            created += 1
    if created:
        recompute_company_fields(
            company, fiscal_year=fiscal_year, log_source=FieldLog.Source.CALC)
    return created


def field_available_to_industry(field, industry_key: str) -> bool:
    """字段是否可用于该产业：按字段所属产业隔离，空归属旧字段兼容兜底。"""
    if not industry_key:
        return True
    owner = str(field.industry_key or '').strip()
    if owner:
        return owner == str(industry_key)
    # 兼容尚未被产业隔离迁移拆分的旧共享行，以及历史遗留的空归属字段。
    keys = [str(key) for key in (field.industry_keys or []) if key]
    if keys:
        return str(industry_key) in keys
    plugin_key = str(field.plugin_key or '').strip()
    return not plugin_key or plugin_key == str(industry_key)


# ---------------------------------------------------------------- 产业插件


def get_industry_module(competition, industry_key):
    """按产业类型键加载产业插件（字段/公式/数据类型/初始值）。"""
    from apps.global_.packages.models import PackagePlugin
    from plugins_runtime import loader

    link = (
        PackagePlugin.objects
        .filter(package__competition=competition, kind='INDUSTRY', key=industry_key)
        .select_related('plugin')
        .order_by('-id')
        .first()
    )
    if link is None:
        return None
    from django.core.files.storage import default_storage
    module, problems = loader.load_plugin(default_storage.path(link.plugin.file_path))
    return None if problems else module


class IndustryInitializationError(Exception):
    """产业插件不能提供有效初始值。"""


def industry_initial_values(competition, industry_key) -> dict:
    """插件故障不得当作空初始值提交，否则重试时会跳过初始化。"""
    try:
        module = get_industry_module(competition, industry_key)
        if module is None:
            raise ValueError('产业插件不存在或校验失败')
        func = getattr(module, 'initial_values', None)
        initial = func() if callable(func) else {f['key']: f.get('default') for f in module.FIELDS}
        if not isinstance(initial, dict):
            raise ValueError('产业初始值必须为字典')
        return initial
    except Exception as exc:
        raise IndustryInitializationError(
            f'产业「{industry_key}」初始化失败，请检查插件文件和初始值后重试') from exc


# ---------------------------------------------------------------- 公式重算


class FormulaError(Exception):
    pass


_ALLOWED_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b if b else 0,
    ast.Pow: lambda a, b: a ** b,
    ast.Mod: lambda a, b: a % b if b else 0,
}
_ALLOWED_UNARY = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
    ast.Not: lambda a: 0 if a else 1,
}
_ALLOWED_CMP = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
}


def _num(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _round(value, digits=0):
    return float(round(_num(value), int(_num(digits))))


def _log(value, base=None):
    """log(x) = 自然对数；log(x, 10) = 以 10 为底。非正数返回 0（不抛错）。"""
    x = _num(value)
    if x <= 0:
        return 0.0
    try:
        if base is None:
            return math.log(x)
        b = _num(base)
        if b <= 0 or b == 1:
            return 0.0
        return math.log(x, b)
    except (ValueError, OverflowError):
        return 0.0


def _sqrt(value):
    x = _num(value)
    return math.sqrt(x) if x > 0 else 0.0


def _pow_pair(a, b):
    try:
        result = _num(a) ** _num(b)
        return float(result) if isinstance(result, (int, float)) else 0.0
    except (OverflowError, ValueError, ZeroDivisionError):
        return 0.0


# IF 为三元函数：条件为真取 a，否则取 b
_FORMULA_FUNCS = {
    'IF': lambda cond, a, b: _num(a) if cond else _num(b),
    'round': _round,
    'roundTo': _round,
    'min': lambda *args: min((_num(x) for x in args), default=0.0),
    'max': lambda *args: max((_num(x) for x in args), default=0.0),
    'abs': lambda value: abs(_num(value)),
    'sqrt': _sqrt,
    'pow': _pow_pair,
    'log': _log,
    'ln': _log,
    'floor': lambda value: float(math.floor(_num(value))),
    'ceil': lambda value: float(math.ceil(_num(value))),
    'int': lambda value: float(int(_num(value))),
}


def evaluate_formula(formula: str, values: dict):
    """安全的公式求值（字段键 / 数字 / 四则 / 比较 / 白名单函数，不使用 eval）。

    支持 IF / round / roundTo / min / max / abs / sqrt / pow / log(x[, base]) / ln /
    floor / ceil / int；未知函数、属性访问、下标等一律抛 :class:`FormulaError`。
    """
    import ast as _ast

    try:
        tree = _ast.parse(formula or '0', mode='eval')
    except SyntaxError as exc:
        raise FormulaError(f'公式语法错误：{exc}') from exc

    def _eval(node):
        if isinstance(node, _ast.Expression):
            return _eval(node.body)
        if isinstance(node, _ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, _ast.Name):
            return _num(values.get(node.id, 0) or 0)
        if isinstance(node, _ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
            try:
                return _ALLOWED_BINOPS[type(node.op)](_eval(node.left), _eval(node.right))
            except ZeroDivisionError:
                return 0.0
        if isinstance(node, _ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY:
            return _ALLOWED_UNARY[type(node.op)](_eval(node.operand))
        if isinstance(node, _ast.Compare):
            left = _eval(node.left)
            for op, comparator in zip(node.ops, node.comparators, strict=False):
                handler = _ALLOWED_CMP.get(type(op))
                if handler is None:
                    raise FormulaError(f'公式包含不支持的比较运算：{_ast.dump(node)}')
                right = _eval(comparator)
                if not handler(left, right):
                    return 0.0
                left = right
            return 1.0
        if isinstance(node, _ast.BoolOp):
            results = [bool(_eval(value)) for value in node.values]
            answer = all(results) if isinstance(node.op, _ast.And) else any(results)
            return 1.0 if answer else 0.0
        if isinstance(node, _ast.Call):
            if not isinstance(node.func, _ast.Name) or node.keywords:
                raise FormulaError(f'公式包含非法函数调用：{_ast.dump(node)}')
            func = _FORMULA_FUNCS.get(node.func.id)
            if func is None:
                raise FormulaError(f'公式使用了不支持的函数：{node.func.id}')
            args = [_eval(arg) for arg in node.args]
            try:
                return float(func(*args))
            except TypeError as exc:
                raise FormulaError(f'函数 {node.func.id} 参数不匹配：{exc}') from exc
        raise FormulaError(f'公式包含非法表达式：{_ast.dump(node)}')

    return _eval(tree)


def flag_formula_cycles() -> list:
    """标记处于循环依赖的公式字段（meta.formulaCycle），返回环列表。

    依赖图为全局图（拷问决策②）：节点是 (industry_key, field_key) 二元组，共享字段
    （industry_key=''）与产业字段在同一张图里，「产业字段 ↔ 共享字段」的跨组环也能检出；
    引用解析与重算一致（本产业定义优先，缺省回退可见的共享字段），共享字段的引用按
    其可见产业取并集（宁可多标，不可漏标）。被标记的字段不再参与重算：导入时应当
    直接拒绝计算，而不是算出一个假值。重复导入/修正公式后会重新判定并清除旧标记。
    返回格式：环内全部节点同属一个产业（或全为共享）时保持平铺键 ['a', 'b']；
    跨产业环用限定名 ['industry/key', '/shared-key']。
    """
    from .formula_graph import find_cycles_in_graph, formula_references

    rows = list(IndustryField.objects.filter(is_calculated=True).exclude(formula=''))
    owned = {}
    shared = {}
    industries = set()
    node_of = {}
    for row in rows:
        industry = str(row.industry_key or '')
        node = (industry, row.field_key)
        node_of[row.pk] = node
        if industry:
            owned[node] = row
            industries.add(industry)
        else:
            shared[node] = row
    if not rows:
        return []

    def resolve_refs(node, row) -> set:
        refs = set()
        for ref in formula_references(row.formula):
            if node[0]:
                # 产业字段引用：本产业定义优先，缺省回退可见的共享字段（与重算同口径）
                if (node[0], ref) in owned:
                    refs.add((node[0], ref))
                elif ('', ref) in shared and shared_field_visible_to(
                        shared[('', ref)], node[0]):
                    refs.add(('', ref))
            else:
                # 共享字段引用：按其可见的各产业上下文解析（并集），共享回退恒可达
                if ('', ref) in shared:
                    refs.add(('', ref))
                for industry in industries:
                    if (industry, ref) in owned and shared_field_visible_to(row, industry):
                        refs.add((industry, ref))
        return refs

    graph = {}
    for node, row in owned.items():
        graph[node] = resolve_refs(node, row)
    for node, row in shared.items():
        graph[node] = resolve_refs(node, row)

    cycles = find_cycles_in_graph(graph)
    members = {node for cycle in cycles for node in cycle}

    def format_cycle(cycle) -> list:
        cycle_industries = {node[0] for node in cycle}
        if len(cycle_industries) == 1 and next(iter(cycle_industries)):
            # 同产业环：保持既有平铺键格式（['a', 'b']）
            return [key for _industry, key in cycle]
        # 跨产业/含共享字段环：限定名，共享字段用 '/key'
        return [f'{industry}/{key}' if industry else f'/{key}'
                for industry, key in cycle]

    formatted = [format_cycle(cycle) for cycle in cycles]

    for row in rows:
        node = node_of[row.pk]
        meta = dict(row.meta or {})
        flagged = node in members
        if bool(meta.get('formulaCycle')) == flagged:
            continue
        meta['formulaCycle'] = flagged
        row.meta = meta
        row.save(update_fields=['meta'])
    return formatted


def _consumer_demand_total(company) -> float:
    """特殊键 consumerDemand 的取值：公司所属区域的需求总量之和（缺省 0）。

    区域归属统一口径（拷问决策⑥）：FK ∪ location 匹配，公司可同时归属多区域，
    需求取各区域之和。懒导入 regions 模块避免应用间循环依赖；无区域归属直接返回 0。
    """
    try:
        from apps.competition.regions.services import (
            company_region_ids, consumer_demand_total_for_regions,
        )

        return consumer_demand_total_for_regions(company_region_ids(company))
    except Exception:
        return 0.0


def region_consumer_demand_total(region_id) -> float:
    """某区域的消费者需求总量（`consumerDemand` 的取值，缺省 0）。

    区域字段公式与公司字段公式共用这一口径：`ConsumerDemand.quantity` 求和。
    """
    if not region_id:
        return 0.0
    try:
        from django.db.models import Sum

        from apps.competition.regions.models import ConsumerDemand
        total = ConsumerDemand.objects.filter(region_id=region_id).aggregate(
            t=Sum('quantity'))['t']
        return float(total or 0)
    except Exception:
        return 0.0


def recompute_company_fields(company, *, fiscal_year=None, only_keys=None,
                             operator=None, log_source=None, changed_keys=None,
                             historical_values=None, historical_formulas=None):
    """公式级联重算（插件 recompute / 字段 formula）：多轮传播至稳定。

    - 轮数按公式字段数自适应（链深 >3 也能算对）；
    - 状态重复即停止（循环公式不再空转到上限）；
    - 单个公式出错只跳过该字段并记日志，不让整次重算（乃至合同落账）失败。
    - ``changed_keys`` 可选集合：回传本次新建或改值的公式字段键，供快照刷新使用。
    """
    defs = {
        key: field for key, field in company_industry_field_map(
            company, IndustryField.objects.filter(is_calculated=True)).items()
        if field.formula
        and not (field.meta or {}).get('formulaCycle')   # 循环公式导入时已拒绝计算
        and (only_keys is None or key in only_keys)
    }
    if not defs:
        return 0

    def _get(key):
        if historical_values is not None:
            try:
                return float(historical_values.get(key) or 0)
            except (TypeError, ValueError):
                return 0.0
        row = None
        if fiscal_year is not None:
            row = CompanyFieldValue.objects.filter(
                company=company, field_key=key, fiscal_year=fiscal_year).first()
        if row is None:
            # 与合同引擎 _read_value 同口径：精确财年行 → 最新财年行 → 无财年行
            row = (
                CompanyFieldValue.objects
                .filter(company=company, field_key=key, fiscal_year__isnull=False)
                .order_by('-fiscal_year__year')
                .first()
            )
        if row is None:
            row = CompanyFieldValue.objects.filter(
                company=company, field_key=key, fiscal_year__isnull=True).first()
        try:
            return float(row.value) if row and row.value is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    changed = 0
    from apps.competition.fieldlogs.models import FieldChange
    from apps.competition.fieldlogs.services import record_field_change

    chain_source = log_source or FieldLog.Source.CALC
    seen_states = set()
    max_passes = min(max(len(defs) + 1, 3), 25)
    for _pass in range(max_passes):
        company_fields = company_industry_field_map(company)
        values = {key: _get(key) for key in company_fields}
        # 特殊键 consumerDemand：该区域消费者需求总量（公式可直接引用；无区域/无需求时为 0）
        values['consumerDemand'] = _consumer_demand_total(company)

        snapshot = tuple(sorted((key, round(value, 6)) for key, value in values.items()))
        if snapshot in seen_states:
            # 循环公式：值开始重复（振荡或已稳定），再算也不会收敛
            logger.warning('公式重算出现循环依赖，已停止：company=%s', company.pk)
            break
        seen_states.add(snapshot)

        pass_changed = 0
        for key, definition in defs.items():
            try:
                new_value = float(evaluate_formula(definition.formula, values))
            except FormulaError as exc:
                logger.warning('公式求值失败，跳过字段 %s：%s', definition.field_key, exc)
                continue
            if historical_values is not None:
                # 历史实体公式仅进入快照，不能写回共享的实时行。
                previous = historical_values.get(key)
                historical_values[key] = new_value
                if definition.data_table == IndustryField.DataTable.ENTITY:
                    historical_formulas[company.pk, key] = new_value
                    if changed_keys is not None:
                        changed_keys.add(key)
                    pass_changed += int(previous != new_value)
                    continue
            target_fy = fiscal_year if definition.data_table == IndustryField.DataTable.FINANCE else None
            row, _created = CompanyFieldValue.objects.get_or_create(
                company=company, field_key=key, fiscal_year=target_fy,
                defaults={'value': new_value, 'version': 1},
            )
            if _created:
                record_field_change(
                    target=FieldChange.Target.COMPANY,
                    company=company, field_key=key, fiscal_year=target_fy,
                    op='SET', value=new_value, before=None, after=new_value,
                    source=chain_source, role=FieldChange.Role.OTHER,
                    operator=operator,
                )
                if changed_keys is not None:
                    changed_keys.add(key)
                pass_changed += 1
            elif row.value != new_value:
                old_value = row.value
                row.value = new_value
                row.version += 1
                row.save(update_fields=['value', 'version', 'updated_at'])
                record_field_change(
                    target=FieldChange.Target.COMPANY,
                    company=company, field_key=key, fiscal_year=target_fy,
                    op='SET', value=new_value, before=old_value,
                    after=new_value, source=chain_source,
                    role=FieldChange.Role.OTHER, operator=operator,
                )
                if changed_keys is not None:
                    changed_keys.add(key)
                pass_changed += 1
                if log_source:
                    FieldLog.objects.create(
                        company=company, field_key=key,
                        data_table=definition.data_table,
                        event=FieldLog.Event.VALUE_CHANGE, op='SET',
                        before_raw=old_value, after_raw=new_value,
                        source=log_source,
                        operator_id=getattr(operator, 'id', None),
                        operator_username=getattr(operator, 'username', ''),
                    )
        changed += pass_changed
        if not pass_changed:
            break
    del _pass
    return changed
