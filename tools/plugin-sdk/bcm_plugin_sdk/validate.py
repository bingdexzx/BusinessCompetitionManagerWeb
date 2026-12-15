"""静态校验插件源码（不起 Django，编辑器/终端都能用）。

    python -m bcm_plugin_sdk check plugins/contract_x.py

返回问题列表；也可以在自己的脚本里用 ``from bcm_plugin_sdk.validate import validate_source``。
"""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path

from . import schema as _schema

# 与 BusinessCompetitionManagerWeb/plugins_runtime/ast_guard.py（导入期扫描）保持一致，
# 确保这里通过 ⇒ 导入也通过（避免「编辑器校验过、导入被拒」）。
#
# 插件运行在 BCM 进程内；导入采用白名单而不是黑名单。白名单仍不是完整的沙箱，
# 但至少不会再因为漏掉某个危险标准库模块而放行任意代码。
ALLOWED_MODULES = {
    '__future__', 'typing', 'json', 'math', 'random', 'datetime', 'decimal',
    'itertools', 'functools', 'collections', 're', 'hashlib', 'bisect',
    'heapq', 'array', 'numbers', 'abc',
    'bcm_plugin_sdk',
}
FROM_ONLY_MODULES = {'__future__', 'typing'}
ALLOWED_TYPING_IMPORTS = {
    'TYPE_CHECKING', 'Any', 'Optional', 'Union', 'Literal', 'NotRequired',
    'TypedDict', 'Callable', 'Iterable', 'Iterator', 'Sequence', 'Mapping',
    'MutableMapping', 'List', 'Dict', 'Tuple', 'Set', 'FrozenSet', 'Final',
    'ClassVar', 'Annotated', 'Self', 'Never', 'cast', 'Protocol', 'TypeVar',
    'Generic', 'overload', 'TypeAlias', 'NoReturn', 'Generator',
    'AsyncIterable', 'AsyncIterator', 'Awaitable', 'Coroutine', 'Pattern',
    'Match', 'SupportsInt', 'SupportsFloat', 'SupportsBytes', 'SupportsIndex',
}
FORBIDDEN_SDK_IMPORTS = {
    'runner', 'validate', 'schema', 'regions', '_runtime', '_schema',
    'validate_source', 'validate_file', 'load_plugin_local',
    'run_case_file', 'run_contract_case', 'main',
}
FORBIDDEN_CALLS = {
    'eval', 'exec', 'compile', 'open', '__import__', 'getattr', 'setattr',
    'delattr', 'globals', 'locals', 'vars', 'input', 'breakpoint',
    'memoryview', 'exit', 'quit',
    '__builtins__', '__loader__', '__spec__', '__package__',
}
FORBIDDEN_ATTRS = {
    'system', 'popen', 'spawn', 'fork', 'execv', 'execve',
    'urlopen', 'create_connection', 'check_output', 'check_call',
    'f_globals', 'f_locals', 'gi_frame', 'tb_frame', 'cr_frame',
    '__subclasses__', '__bases__', '__mro__', '__globals__',
    '__builtins__', '__loader__', '__spec__', '__dict__', '__code__',
    '__closure__', '__class__', '__getattribute__', 'f_back', 'f_code',
    '__reduce__', '__reduce_ex__',
    # 允许模块的内部子模块/解释器入口：不让插件通过属性遍历拿到 sys/builtins。
    'sys', 'os', 'io', 'types', 'builtins', 'importlib', 'subprocess',
    'pathlib', 'codecs', 'decoder', 'encoder', 'scanner', '_os', '_random',
    '_collections_abc', '_sys', 'abc', '_casefix', '_compiler', '_constants',
    '_parser', '_sre', 'copyreg', 'enum', 'stdlib_re', 'warnings',
    'contextlib', 'operator', '_hashlib', 'functools', 're',
    'runner', 'validate', 'schema', 'regions', '_runtime',
    'validate_source', 'validate_file', 'load_plugin_local',
    'run_case_file', 'run_contract_case',
}
VALID_FIELD_TYPES = {
    'NUMBER', 'TEXT', 'BOOLEAN', 'BOOL',
}
VALID_INDUSTRY_FIELD_TYPES = {
    'NUMBER', 'TEXT', 'BOOL', 'BOOLEAN', 'REF', 'DATE', 'DICT', 'LIST',
}
VALID_TABLES = {
    'materials', 'parts', 'products', 'map_nodes', 'cities', 'vehicles',
    'companies', 'regions', 'fuels', 'tech_nodes', 'infrastructures',
    'warehouses', 'production_lines',
}


_BUILDERS = {
    name: getattr(_schema, name)
    for name in ('number_field', 'text_field', 'bool_field', 'ref_field',
                 'list_field', 'list_sub_field', 'party_role', 'industry_field',
                 'industry_number_field', 'industry_text_field', 'industry_bool_field',
                 'industry_dict_field', 'industry_list_field')
}


def _safe_eval(node):
    """优先 literal_eval；遇到 SDK 构造函数则调用同名函数求值。"""
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError):
        pass
    if isinstance(node, ast.List):
        return [_safe_eval(item) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_safe_eval(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return {_safe_eval(k): _safe_eval(v) for k, v in zip(node.keys, node.values, strict=False)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_safe_eval(node.operand)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        builder = _BUILDERS.get(node.func.id)
        if builder is not None:
            args = [_safe_eval(arg) for arg in node.args]
            kwargs = {kw.arg: _safe_eval(kw.value) for kw in node.keywords if kw.arg}
            return builder(*args, **kwargs)
    raise ValueError('unsupported expression')


def _literal_constants(tree: ast.Module) -> dict:
    values: dict = {}
    for node in tree.body:
        targets = []
        value = None
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target]
            value = node.value
        for target in targets:
            if value is None:
                values[target.id] = None
                continue
            try:
                values[target.id] = _safe_eval(value)
            except (ValueError, SyntaxError):
                values[target.id] = None
    return values


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def _check_signature(problems: list[str], name: str, function: ast.FunctionDef) -> None:
    positional = list(function.args.posonlyargs) + list(function.args.args)
    total = len(positional) + len(function.args.kwonlyargs)
    if total != 1:
        problems.append(f'{name}(ctx) 需要且只需要一个参数 ctx')
    if function.args.vararg or function.args.kwarg:
        problems.append(f'{name}(ctx) 不支持 *args/**kwargs')
    if function.args.kwonlyargs:
        problems.append(f'{name}(ctx) 参数必须是位置参数')


def _check_field(problems: list[str], where: str, field) -> None:
    if not isinstance(field, dict):
        problems.append(f'{where} 必须是对象')
        return
    if not field.get('key'):
        problems.append(f'{where}.key 不能为空')
    if not field.get('label'):
        problems.append(f'{where}.label 不能为空')
    field_type = str(field.get('type') or '')
    if field_type.upper() in VALID_FIELD_TYPES:
        return
    prefix, _, table = field_type.partition(':')
    if prefix.upper() not in ('REF', 'LIST') or table not in VALID_TABLES:
        problems.append(f'{where}.type 非法：{field_type!r}（NUMBER/TEXT/BOOLEAN/REF:<表>/LIST:<表>）')
        return
    if prefix.upper() == 'LIST':
        if not field.get('itemLabel'):
            problems.append(f'{where}.itemLabel 建议填写（清单条目的中文名）')
        for index, sub in enumerate(field.get('fields') or []):
            if not isinstance(sub, dict) or not sub.get('key'):
                problems.append(f'{where}.fields[{index}] 缺少 key')
            elif str(sub.get('type', 'NUMBER')).upper() != 'NUMBER':
                problems.append(f'{where}.fields[{index}].type 目前只支持 NUMBER')


VALID_TIMER_TRIGGERS = {'FY_START', 'FY_END'}
VALID_TIMER_OPS = {'SET', 'ADD', 'SUB'}
TIMER_ADD_SUB_TYPES = {'NUMBER', 'DICT', 'LIST'}


def _timer_field_problem(field: dict, field_types: dict | None = None) -> str:
    """财年定时器配置问题；空字符串表示无需处理。"""
    if not field.get('timerEnabled'):
        return ''
    if str(field.get('formula') or '').strip():
        return '财年定时器不能与公式同时配置（公式会实时重算并覆盖定时器）'
    if str(field.get('timerTrigger') or '').upper() not in VALID_TIMER_TRIGGERS:
        return '启用了财年定时器但缺少合法 timerTrigger（FY_START/FY_END）'
    op = str(field.get('timerOp') or '').upper()
    if op not in VALID_TIMER_OPS:
        return '启用了财年定时器但未配置 timerOp（SET/ADD/SUB）'
    field_type = str(field.get('type') or 'NUMBER').upper()
    if field_type == 'BOOLEAN':
        field_type = 'BOOL'
    value_field = field.get('timerValueField')
    if value_field is not None and not isinstance(value_field, str):
        return '财年定时器引用字段必须是字段键文本'
    source_key = str(value_field or '').strip()
    if op in ('ADD', 'SUB') and field_type not in TIMER_ADD_SUB_TYPES:
        return f'{field_type} 字段不支持 {op} 定时操作'
    if source_key:
        if source_key == str(field.get('key') or '').strip():
            return '财年定时器不能引用自身'
        if field_types is not None:
            source_type = field_types.get(source_key)
            if source_type is None:
                return f'财年定时器引用了未定义的字段：{source_key}'
            if str(source_type or 'NUMBER').upper() == 'BOOLEAN':
                source_type = 'BOOL'
            else:
                source_type = str(source_type or 'NUMBER').upper()
            if source_type != field_type:
                return f'财年定时器引用字段 {source_key} 的类型必须与目标字段一致'
        return ''
    if 'timerValue' not in field or field.get('timerValue') is None:
        return '启用了财年定时器但未配置 timerValue'
    value = field.get('timerValue')
    if field_type == 'NUMBER':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return '定时值必须是有限数字'
        try:
            finite = math.isfinite(float(value))
        except (OverflowError, ValueError):
            finite = False
        if not finite:
            return '定时值必须是有限数字'
    elif field_type == 'BOOL' and not isinstance(value, bool):
        return '定时值必须是布尔值'
    elif field_type in ('TEXT', 'REF', 'DATE') and not isinstance(value, str):
        return '定时值必须是文本'
    elif field_type == 'DICT' and not isinstance(value, dict):
        return '定时值必须是字典'
    elif field_type == 'LIST' and not isinstance(value, list):
        return '定时值必须是列表'
    elif field_type not in VALID_INDUSTRY_FIELD_TYPES:
        return f'字段类型 {field_type} 不支持财年定时器'
    return ''


def validate_source(source: str, filename: str = '<plugin>') -> list[str]:
    """校验一段插件源码，返回问题列表（空 = 通过）。"""
    problems: list[str] = []
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return [f'语法错误：{exc}']

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name in FROM_ONLY_MODULES:
                    problems.append(
                        f'禁止直接 import {name}（请使用 from {name} import ...）')
                elif name not in ALLOWED_MODULES:
                    problems.append(f'禁止 import {name}（不在允许模块列表）')
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                problems.append('禁止使用相对导入')
                continue
            module = node.module or ''
            if module not in ALLOWED_MODULES:
                problems.append(f'禁止 from {module} import ...（不在允许模块列表）')
                continue
            for alias in node.names:
                imported = alias.name
                if imported == '*':
                    problems.append(f'禁止使用 from {module} import *')
                    continue
                if imported.startswith('_') or imported in FORBIDDEN_ATTRS:
                    problems.append(f'禁止从 {module} 导入 {imported}')
                    continue
                if module == 'typing' and imported not in ALLOWED_TYPING_IMPORTS:
                    problems.append(f'禁止从 typing 导入 {imported}')
                elif module == 'bcm_plugin_sdk' and imported in FORBIDDEN_SDK_IMPORTS:
                    problems.append(f'禁止从 bcm_plugin_sdk 导入开发接口 {imported}')
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_CALLS:
                problems.append(f'禁止调用 {node.func.id}()')
        elif isinstance(node, ast.Attribute) and node.attr.startswith('__'):
            problems.append(f'禁止访问 {node.attr}')
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            problems.append(f'禁止访问 {node.attr}')
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in FORBIDDEN_CALLS:
                problems.append(f'禁止引用 {node.id}')

    constants = _literal_constants(tree)
    functions = _functions(tree)

    if 'CONTRACT_KEY' in constants:
        key = constants.get('CONTRACT_KEY')
        if key is None:
            problems.append('合同插件缺少常量 CONTRACT_KEY')
        elif not isinstance(key, str) or not key.isidentifier():
            problems.append(f'CONTRACT_KEY 非法：{key!r}（必须是合法标识符）')
        display_name = constants.get('CONTRACT_NAME')
        if isinstance(display_name, str) and display_name and not display_name.strip():
            problems.append('CONTRACT_NAME 不能为空（合同类型中文显示名）')
        elif display_name is not None and not isinstance(display_name, str):
            problems.append('CONTRACT_NAME 必须是字符串')
        for name in ('CONTRACT_NAME', 'PARTY_ROLES', 'INPUT_SCHEMA'):
            value = constants.get(name)
            # INPUT_SCHEMA 允许空列表（有些合同没有用户输入，值写死在插件里），
            # 与服务端 loader / package-tools 保持一致。
            if value is None or (name != 'INPUT_SCHEMA' and not value):
                problems.append(f'合同插件缺少常量 {name}')
        for name in ('check', 'apply'):
            if name not in functions:
                problems.append(f'合同插件缺少函数 {name}(ctx)')
            else:
                _check_signature(problems, name, functions[name])
        roles = constants.get('PARTY_ROLES') or []
        if not isinstance(roles, list) or not roles:
            problems.append('PARTY_ROLES 必须是非空列表')
        else:
            seen = set()
            for index, role in enumerate(roles):
                if not isinstance(role, dict) or not role.get('role'):
                    problems.append(f'PARTY_ROLES[{index}] 缺少 role')
                    continue
                if role['role'] in seen:
                    problems.append(f'参与方角色重复：{role["role"]}')
                seen.add(role['role'])
                if not str(role.get('label') or '').strip():
                    problems.append(f'PARTY_ROLES[{index}]（{role["role"]}）缺少 label')
        schema = constants.get('INPUT_SCHEMA') or []
        if not isinstance(schema, list):
            problems.append('INPUT_SCHEMA 必须是列表')
        else:
            keys = set()
            for index, field in enumerate(schema):
                _check_field(problems, f'INPUT_SCHEMA[{index}]', field)
                if isinstance(field, dict) and field.get('key') in keys:
                    problems.append(f'输入项 key 重复：{field["key"]}')
                if isinstance(field, dict):
                    keys.add(field.get('key'))
    elif 'INDUSTRY_KEY' in constants:
        key = constants.get('INDUSTRY_KEY')
        if key is None:
            problems.append('产业插件缺少常量 INDUSTRY_KEY')
        elif not isinstance(key, str) or not key.isidentifier():
            problems.append(f'INDUSTRY_KEY 非法：{key!r}（必须是合法标识符）')
        display_name = constants.get('INDUSTRY_NAME')
        if isinstance(display_name, str) and display_name and not display_name.strip():
            problems.append('INDUSTRY_NAME 不能为空（产业类型中文显示名）')
        elif display_name is not None and not isinstance(display_name, str):
            problems.append('INDUSTRY_NAME 必须是字符串')
        for name in ('INDUSTRY_NAME', 'FIELDS'):
            if not constants.get(name):
                problems.append(f'产业插件缺少常量 {name}')
        fields = constants.get('FIELDS') or []
        if not isinstance(fields, list) or not fields:
            problems.append('FIELDS 必须是非空列表')
        else:
            keys = set()
            field_types = {
                str(item.get('key')): str(item.get('type') or 'NUMBER').upper()
                for item in fields
                if isinstance(item, dict) and item.get('key')
            }
            for index, field in enumerate(fields):
                if not isinstance(field, dict) or not field.get('key'):
                    problems.append(f'FIELDS[{index}] 缺少 key')
                    continue
                if field['key'] in keys:
                    problems.append(f'字段 key 重复：{field["key"]}')
                keys.add(field['key'])
                if not str(field.get('name') or '').strip():
                    problems.append(f'FIELDS[{index}]（{field["key"]}）缺少 name')
                if field.get('table') not in ('entity', 'finance'):
                    problems.append(f'FIELDS[{index}].table 必须是 entity|finance')
                field_type = str(field.get('type') or 'NUMBER').upper()
                if field_type not in VALID_INDUSTRY_FIELD_TYPES:
                    problems.append(
                        f'FIELDS[{index}].type 非法：{field.get("type")}'
                        '（NUMBER/TEXT/BOOL/REF/DATE/DICT/LIST）')
                elif field.get('formula') and field_type != 'NUMBER':
                    problems.append(f'FIELDS[{index}] 只有 NUMBER 字段可以写 formula')
                timer_problem = _timer_field_problem(field, field_types)
                if timer_problem:
                    problems.append(f'FIELDS[{index}]（{field["key"]}）：{timer_problem}')
    else:
        problems.append('既不是合同插件（CONTRACT_KEY）也不是产业插件（INDUSTRY_KEY）')
    return problems


def validate_file(path: Path) -> list[str]:
    try:
        source = path.read_text(encoding='utf-8')
    except OSError as exc:
        return [f'读取失败：{exc}']
    return validate_source(source, str(path))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ('-h', '--help'):
        print('用法：python -m bcm_plugin_sdk check <插件.py> [更多文件...]')
        print('      python -m bcm_plugin_sdk check --all <目录>')
        print('      python -m bcm_plugin_sdk run <合同插件.py> [--case 用例.json] [--json] [--strict]')
        return 0
    if argv[0] == 'check':
        argv = argv[1:]
    if argv and argv[0] == '--all':
        directory = Path(argv[1] if len(argv) > 1 else '.')
        files = sorted(directory.rglob('*.py'))
    else:
        files = [Path(item) for item in argv]
    failed = 0
    for path in files:
        problems = validate_file(path)
        if problems:
            failed += 1
            print(f'✗ {path}')
            for problem in problems:
                print(f'    - {problem}')
        else:
            print(f'✓ {path}')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
