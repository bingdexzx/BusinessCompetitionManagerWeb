#!/usr/bin/env python3
"""比赛包工程工具：创建 / 校验 / 打包。

命令：
    python tools/package-tools/package_tools.py init  <目录>          # 创建包工程脚手架
    python tools/package-tools/package_tools.py check <目录|zip>      # 校验包工程/比赛包
    python tools/package-tools/package_tools.py test  <目录|zip> [--case cases.json]
                                                                     # 结构校验 + 按用例试跑全部合同插件
    python tools/package-tools/package_tools.py build <目录> [--out x.zip]  # 重算 hash 并打包

校验内容：manifest 结构；插件文件存在 / sha256 / kind / key / version 合法；插件源码 AST 危险调用
扫描及 CONTRACT_KEY / INPUT_SCHEMA / check / apply 等符号；插件 key 与 manifest 一致、角色/输入项
类型合法；xlsx 表头/工作表合规；zip 路径穿越（zip-slip）；`test` 试跑时按 `field_types` 校验
效果增减值与目标字段类型（`DICT`/`LIST` 的 `ADD`/`SUB` 值必须分别是对象/数组，标量字段不允许增减）。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    print('缺少 PyYAML：请先 pip install pyyaml')
    raise SystemExit(2) from None

try:
    from openpyxl import Workbook, load_workbook
except ImportError:  # pragma: no cover
    Workbook = None
    load_workbook = None

# 与 BusinessCompetitionManagerWeb/plugins_runtime/ast_guard.py、SDK validate.py
# 保持一致的导入白名单；允许列表之外的模块一律拒绝。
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
    'sys', 'os', 'io', 'types', 'builtins', 'importlib', 'subprocess',
    'pathlib', 'codecs', 'decoder', 'encoder', 'scanner', '_os', '_random',
    '_collections_abc', '_sys', 'abc', '_casefix', '_compiler', '_constants',
    '_parser', '_sre', 'copyreg', 'enum', 'stdlib_re', 'warnings',
    'contextlib', 'operator', '_hashlib', 'functools', 're',
    'runner', 'validate', 'schema', 'regions', '_runtime',
    'validate_source', 'validate_file', 'load_plugin_local',
    'run_case_file', 'run_contract_case',
}
INDUSTRY_FIELD_TYPES = {
    'NUMBER', 'TEXT', 'BOOL', 'BOOLEAN', 'REF', 'DATE', 'DICT', 'LIST',
}

INPUT_TYPES = re.compile(
    r'^(NUMBER|TEXT|BOOLEAN|BOOL|REF:[a-z_]+|LIST:[a-z_]+)$', re.IGNORECASE)
LIST_TABLES = {'materials', 'parts', 'products', 'map_nodes', 'cities',
               'vehicles', 'companies', 'regions', 'fuels', 'tech_nodes',
               'infrastructures', 'warehouses', 'production_lines'}

ERRORS: list[str] = []
WARNINGS: list[str] = []


def error(message: str) -> None:
    ERRORS.append(message)


def warn(message: str) -> None:
    WARNINGS.append(message)


def ok(message: str) -> None:
    print(f'  ✓ {message}')


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _contained_path(root: Path, rel) -> Path | None:
    """相对路径解析到包内；绝对路径、盘符或 ../ 越界返回 None。"""
    text = str(rel or '').strip()
    if not text:
        return None
    candidate = Path(text)
    if candidate.is_absolute() or candidate.drive or candidate.anchor:
        return None
    root_abs = root.resolve()
    target = (root_abs / candidate).resolve()
    if target == root_abs or root_abs not in target.parents:
        return None
    return target


# ---------------------------------------------------------------- 创建工程
CONTRACT_TEMPLATE = '''"""合同插件示例（复制后修改）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bcm_plugin_sdk import InputSchema, PartyRoles, number_field, party_role

if TYPE_CHECKING:  # 类型提示用；Effect 由引擎注入
    from bcm_plugin_sdk import ContractContext, Effect

CONTRACT_KEY = "example_purchase"
CONTRACT_NAME = "示例采购合同"

PARTY_ROLES: PartyRoles = [
    party_role("buyer", "买方"),
    party_role("seller", "卖方"),
]

INPUT_SCHEMA: InputSchema = [
    number_field("quantity", "数量", min=1),
    number_field("unitPrice", "单价", min=0),
]


def check(ctx: ContractContext) -> list[str]:
    problems: list[str] = []
    total = ctx.input_number("quantity") * ctx.input_number("unitPrice")
    if ctx.company_field("buyer", "cash", 0) < total:
        problems.append("买方资金不足")
    return problems


def apply(ctx: ContractContext) -> list[Effect]:
    total = ctx.input_number("quantity") * ctx.input_number("unitPrice")
    return [
        Effect.sub("buyer", "cash", total),
        Effect.add("seller", "cash", total),
    ]
'''

INDUSTRY_TEMPLATE = '''"""产业插件示例（复制后修改）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bcm_plugin_sdk import IndustryFieldSpec, industry_field

if TYPE_CHECKING:
    from bcm_plugin_sdk import IndustryContext

INDUSTRY_KEY = "example_industry"
INDUSTRY_NAME = "示例产业"

FIELDS: list[IndustryFieldSpec] = [
    industry_field("cash", "现金", table="finance", default=100000),
    industry_field("capacity", "产能", table="entity", default=10),
]
'''

DASHBOARD_TEMPLATE = {
    'title': '经营看板',
    'components': [
        {'id': 'cash', 'type': 'number', 'title': '现金合计',
         'bind': {'table': 'finance', 'fieldKey': 'cash', 'aggregate': 'sum'}},
        {'id': 'capacity', 'type': 'gauge', 'title': '产能',
         'bind': {'table': 'entity', 'fieldKey': 'capacity',
                  'aggregate': 'latest', 'max': 100}},
        {'id': 'note', 'type': 'text', 'title': '说明', 'text': '示例仪表盘，可自行修改'},
    ],
    'industries': {
        'example_industry': {
            'title': '示例产业',
            'components': [
                {'id': 'i_cash', 'type': 'number', 'title': '产业现金',
                 'bind': {'table': 'finance', 'fieldKey': 'cash', 'aggregate': 'sum'}},
            ],
        },
    },
}

REGION_FIELDS_TEMPLATE = {
    'fields': [
        {'key': 'market_capacity', 'name': '市场容量', 'type': 'NUMBER', 'default': 100},
        {'key': 'license', 'name': '经营许可', 'type': 'BOOL', 'default': False},
        {'key': 'level', 'name': '等级', 'type': 'TEXT', 'default': '二线'},
    ],
}

PACKAGE_README = '''# 比赛包工程

```bash
# 校验（目录或 zip）
python tools/package-tools/package_tools.py check .

# 重算 sha256 并打包
python tools/package-tools/package_tools.py build . --out ../my_package.zip
```

结构：

```
manifest.yaml
plugins/
  contract_example.py
  industry_example.py
sheets/
  industries.xlsx
  contracts.xlsx
```

修改插件后记得重新 `build`（会重写 manifest 里的 sha256），否则导入会校验失败。
'''


def _write_xlsx(path: Path, sheets: dict[str, tuple[list, list[list]]]) -> None:
    if Workbook is None:
        print('缺少 openpyxl，无法创建 xlsx')
        raise SystemExit(2)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    first = True
    for name, (headers, rows) in sheets.items():
        worksheet = workbook.active if first else workbook.create_sheet(name)
        if first:
            worksheet.title = name
            first = False
        worksheet.append(headers)
        for row in rows:
            worksheet.append(row)
    workbook.save(path)


def cmd_init(args) -> int:
    root = Path(args.directory).resolve()
    if root.exists() and any(root.iterdir()):
        print(f'目录非空，拒绝覆盖：{root}')
        return 1
    (root / 'plugins').mkdir(parents=True, exist_ok=True)
    (root / 'sheets').mkdir(parents=True, exist_ok=True)
    (root / 'plugins' / 'contract_example.py').write_text(CONTRACT_TEMPLATE, encoding='utf-8')
    (root / 'plugins' / 'industry_example.py').write_text(INDUSTRY_TEMPLATE, encoding='utf-8')
    (root / 'README.md').write_text(PACKAGE_README, encoding='utf-8')
    (root / 'dashboard.json').write_text(
        json.dumps(DASHBOARD_TEMPLATE, ensure_ascii=False, indent=2), encoding='utf-8')
    (root / 'region-fields.json').write_text(
        json.dumps(REGION_FIELDS_TEMPLATE, ensure_ascii=False, indent=2), encoding='utf-8')

    sdk_path = str((Path(__file__).resolve().parents[2] / 'tools' / 'plugin-sdk'))
    (root / '.vscode').mkdir(exist_ok=True)
    (root / '.vscode' / 'settings.json').write_text(json.dumps({
        'python.analysis.extraPaths': [sdk_path],
        'python.analysis.typeCheckingMode': 'basic',
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    (root / 'pyrightconfig.json').write_text(json.dumps({
        'extraPaths': [sdk_path],
        'typeCheckingMode': 'basic',
        'pythonVersion': '3.12',
    }, ensure_ascii=False, indent=2), encoding='utf-8')

    _write_xlsx(root / 'sheets' / 'industries.xlsx', {
        'industries': (
            ['industryKey', 'name', 'pluginFile', 'description'],
            [['example_industry', '示例产业', 'plugins/industry_example.py', '示例产业']],
        ),
        'fields': (
            ['industryKey', 'fieldKey', 'name', 'type', 'defaultValue', 'formula',
             'table', 'isCalculated', 'timerEnabled', 'timerTrigger'],
            [['example_industry', 'cash', '现金', 'NUMBER', 100000, '', 'finance',
              'FALSE', 'FALSE', '']],
        ),
    })
    _write_xlsx(root / 'sheets' / 'contracts.xlsx', {
        'contracts': (
            ['contractTypeKey', 'name', 'partiesJSON', 'inputsJSON', 'fiscalYear', 'notes'],
            [],
        ),
    })

    manifest = {
        'packageVersion': '1.0',
        'dashboard': 'dashboard.json',
        'regionFields': 'region-fields.json',
        'competition': {'name': '新的比赛'},
        'plugins': [
            {'file': 'plugins/contract_example.py', 'kind': 'CONTRACT',
             'key': 'example_purchase', 'name': '示例采购合同', 'version': '1.0.0',
             'sha256': sha256_file(root / 'plugins/contract_example.py')},
            {'file': 'plugins/industry_example.py', 'kind': 'INDUSTRY',
             'key': 'example_industry', 'name': '示例产业', 'version': '1.0.0',
             'sha256': sha256_file(root / 'plugins/industry_example.py')},
        ],
        'sheets': [
            {'file': 'sheets/industries.xlsx',
             'sha256': sha256_file(root / 'sheets/industries.xlsx')},
            {'file': 'sheets/contracts.xlsx',
             'sha256': sha256_file(root / 'sheets' / 'contracts.xlsx')},
        ],
    }
    (root / 'manifest.yaml').write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')
    print(f'已创建比赛包工程：{root}')
    print('下一步：python tools/package-tools/package_tools.py check ' + str(root))
    return 0


# ---------------------------------------------------------------- 校验
def scan_plugin(path: Path) -> ast.Module | None:
    try:
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        error(f'{path.name}: 语法错误：{exc}')
        return None
    except OSError as exc:
        error(f'{path.name}: 读取失败：{exc}')
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name in FROM_ONLY_MODULES:
                    error(f'{path.name}: 禁止直接 import {name}（请使用 from {name} import ...）')
                elif name not in ALLOWED_MODULES:
                    error(f'{path.name}: 禁止 import {name}（不在允许模块列表）')
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                error(f'{path.name}: 禁止使用相对导入')
                continue
            module = node.module or ''
            if module not in ALLOWED_MODULES:
                error(f'{path.name}: 禁止 from {module} import ...（不在允许模块列表）')
                continue
            for alias in node.names:
                imported = alias.name
                if imported == '*':
                    error(f'{path.name}: 禁止使用 from {module} import *')
                    continue
                if imported.startswith('_') or imported in FORBIDDEN_ATTRS:
                    error(f'{path.name}: 禁止从 {module} 导入 {imported}')
                    continue
                if module == 'typing' and imported not in ALLOWED_TYPING_IMPORTS:
                    error(f'{path.name}: 禁止从 typing 导入 {imported}')
                elif module == 'bcm_plugin_sdk' and imported in FORBIDDEN_SDK_IMPORTS:
                    error(f'{path.name}: 禁止从 bcm_plugin_sdk 导入开发接口 {imported}')
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_CALLS:
                error(f'{path.name}: 禁止调用 {node.func.id}()')
        elif isinstance(node, ast.Attribute) and node.attr.startswith('__'):
            error(f'{path.name}: 禁止访问 {node.attr}')
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            error(f'{path.name}: 禁止访问 {node.attr}')
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in FORBIDDEN_CALLS:
                error(f'{path.name}: 禁止引用 {node.id}')
    return tree


try:
    from bcm_plugin_sdk import (
        bool_field, industry_bool_field, industry_dict_field, industry_field,
        industry_list_field, industry_number_field, industry_text_field,
        list_field, list_sub_field, number_field, party_role, ref_field, text_field,
    )
except ImportError:  # 允许在没装 SDK 的环境里校验纯 dict 写法的插件
    BUILDERS: dict = {}
else:
    BUILDERS = {
        'number_field': number_field, 'text_field': text_field,
        'bool_field': bool_field, 'ref_field': ref_field,
        'list_field': list_field, 'list_sub_field': list_sub_field,
        'party_role': party_role, 'industry_field': industry_field,
        'industry_number_field': industry_number_field,
        'industry_text_field': industry_text_field,
        'industry_bool_field': industry_bool_field,
        'industry_dict_field': industry_dict_field,
        'industry_list_field': industry_list_field,
    }


def _safe_eval(node):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.List):
        return [_safe_eval(item) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_safe_eval(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return {_safe_eval(k): _safe_eval(v) for k, v in zip(node.keys, node.values, strict=False)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_safe_eval(node.operand)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        builder = BUILDERS.get(node.func.id)
        if builder is not None:
            args = [_safe_eval(arg) for arg in node.args]
            kwargs = {kw.arg: _safe_eval(kw.value) for kw in node.keywords if kw.arg}
            return builder(*args, **kwargs)
    raise ValueError('unsupported expression')


def module_constants(tree: ast.Module) -> dict:
    values = {}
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


def module_functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def validate_plugin(path: Path, entry: dict) -> None:
    tree = scan_plugin(path)
    if tree is None:
        return
    kind = str(entry.get('kind', '')).upper()
    constants = module_constants(tree)
    functions = module_functions(tree)
    expected_key = str(entry.get('key') or '')

    if kind == 'CONTRACT':
        for name in ('CONTRACT_KEY', 'CONTRACT_NAME', 'PARTY_ROLES', 'INPUT_SCHEMA'):
            if name not in constants or constants[name] in (None, ''):
                error(f'{path.name}: 缺少常量 {name}')
        contract_key = constants.get('CONTRACT_KEY')
        if contract_key is not None and (
                not isinstance(contract_key, str) or not contract_key.isidentifier()):
            error(f'{path.name}: CONTRACT_KEY 非法：{contract_key!r}（必须是合法标识符）')
        contract_name = constants.get('CONTRACT_NAME')
        if contract_name is not None and not isinstance(contract_name, str):
            error(f'{path.name}: CONTRACT_NAME 必须是字符串')
        elif isinstance(contract_name, str) and contract_name and not contract_name.strip():
            error(f'{path.name}: CONTRACT_NAME 不能为空（合同类型中文显示名）')
        if constants.get('CONTRACT_KEY') not in (None, expected_key):
            error(f'{path.name}: CONTRACT_KEY={constants.get("CONTRACT_KEY")!r} '
                  f'与 manifest key={expected_key!r} 不一致')
        for name in ('check', 'apply'):
            if name not in functions:
                error(f'{path.name}: 缺少函数 {name}(ctx)')
            else:
                function = functions[name]
                positional = list(function.args.posonlyargs) + list(function.args.args)
                if len(positional) + len(function.args.kwonlyargs) != 1:
                    error(f'{path.name}: 函数 {name}(ctx) 需要且只需要一个参数')
                if function.args.vararg or function.args.kwarg:
                    error(f'{path.name}: 函数 {name}(ctx) 不支持 *args/**kwargs')
        roles = constants.get('PARTY_ROLES') or []
        if not isinstance(roles, list) or not roles:
            error(f'{path.name}: PARTY_ROLES 必须是非空列表')
        else:
            seen = set()
            for role in roles:
                if not isinstance(role, dict) or not role.get('role'):
                    error(f'{path.name}: PARTY_ROLES 每项必须是 {{role,label}}')
                    continue
                if role['role'] in seen:
                    error(f'{path.name}: 参与方角色重复：{role["role"]}')
                seen.add(role['role'])
                if not str(role.get('label') or '').strip():
                    error(f'{path.name}: PARTY_ROLES 角色 {role["role"]} 缺少 label')
        schema = constants.get('INPUT_SCHEMA') or []
        if not isinstance(schema, list):
            error(f'{path.name}: INPUT_SCHEMA 必须是列表')
            schema = []
        seen_keys = set()
        for field in schema:
            if not isinstance(field, dict) or not field.get('key'):
                error(f'{path.name}: INPUT_SCHEMA 每项必须含 key/label/type')
                continue
            if not str(field.get('label') or '').strip():
                error(f'{path.name}: INPUT_SCHEMA 输入项 {field["key"]} 缺少 label')
            key = field['key']
            if key in seen_keys:
                error(f'{path.name}: 输入项 key 重复：{key}')
            seen_keys.add(key)
            field_type = str(field.get('type') or '')
            if not INPUT_TYPES.match(field_type):
                error(f'{path.name}: 输入项 {key} 的 type 非法：{field_type!r}')
            field_type_upper = field_type.upper()
            if field_type_upper.startswith('REF:'):
                table = field_type.split(':', 1)[1].lower()
                if table not in LIST_TABLES:
                    error(f'{path.name}: 引用 {key} 引用了未知表 {table}')
            if field_type.upper().startswith('LIST:'):
                table = field_type.split(':', 1)[1].lower()
                if table not in LIST_TABLES:
                    error(f'{path.name}: 清单 {key} 引用了未知表 {table}')
                if not field.get('itemLabel'):
                    warn(f'{path.name}: 清单 {key} 建议提供 itemLabel')
                for sub in field.get('fields') or []:
                    if not isinstance(sub, dict) or not sub.get('key'):
                        error(f'{path.name}: 清单 {key} 子字段缺少 key')
                    elif str(sub.get('type', '')).upper() != 'NUMBER':
                        warn(f'{path.name}: 清单 {key} 子字段 {sub.get("key")} 目前只支持 NUMBER')
    elif kind == 'INDUSTRY':
        for name in ('INDUSTRY_KEY', 'INDUSTRY_NAME', 'FIELDS'):
            if name not in constants or constants[name] in (None, ''):
                error(f'{path.name}: 缺少常量 {name}')
        industry_key = constants.get('INDUSTRY_KEY')
        if industry_key is not None and (
                not isinstance(industry_key, str) or not industry_key.isidentifier()):
            error(f'{path.name}: INDUSTRY_KEY 非法：{industry_key!r}（必须是合法标识符）')
        industry_name = constants.get('INDUSTRY_NAME')
        if industry_name is not None and not isinstance(industry_name, str):
            error(f'{path.name}: INDUSTRY_NAME 必须是字符串')
        elif isinstance(industry_name, str) and industry_name and not industry_name.strip():
            error(f'{path.name}: INDUSTRY_NAME 不能为空（产业类型中文显示名）')
        if constants.get('INDUSTRY_KEY') not in (None, expected_key):
            error(f'{path.name}: INDUSTRY_KEY 与 manifest key 不一致')
        fields = constants.get('FIELDS') or []
        if not isinstance(fields, list) or not fields:
            error(f'{path.name}: FIELDS 必须是非空列表')
        else:
            seen = set()
            for field in fields:
                if not isinstance(field, dict) or not field.get('key'):
                    error(f'{path.name}: FIELDS 每项必须含 key/name/type/table')
                    continue
                if field['key'] in seen:
                    error(f'{path.name}: 字段 key 重复：{field["key"]}')
                seen.add(field['key'])
                if not str(field.get('name') or '').strip():
                    error(f'{path.name}: 字段 {field["key"]} 缺少 name')
                if field.get('table') not in ('entity', 'finance'):
                    error(f'{path.name}: 字段 {field["key"]} 的 table 必须是 entity/finance')
                field_type = str(field.get('type') or 'NUMBER').upper()
                if field_type not in INDUSTRY_FIELD_TYPES:
                    error(f'{path.name}: 字段 {field["key"]} 的 type 非法：'
                          f'{field.get("type")}（NUMBER/TEXT/BOOL/REF/DATE/DICT/LIST）')
                elif field.get('formula') and field_type != 'NUMBER':
                    error(f'{path.name}: 字段 {field["key"]} 只有 NUMBER 字段可以写 formula')
    else:
        error(f'{path.name}: 未知插件类型 {kind!r}')


def validate_manifest(root: Path) -> dict | None:
    manifest_path = root / 'manifest.yaml'
    if not manifest_path.exists():
        error('缺少 manifest.yaml')
        return None
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding='utf-8'))
    except yaml.YAMLError as exc:
        error(f'manifest.yaml 解析失败：{exc}')
        return None
    if not isinstance(manifest, dict):
        error('manifest.yaml 顶层必须是对象')
        return None
    if not manifest.get('packageVersion'):
        error('manifest.yaml 缺少 packageVersion')
    plugins = manifest.get('plugins')
    if not isinstance(plugins, list) or not plugins:
        error('manifest.yaml 缺少 plugins 列表')
        plugins = []
    seen_keys = set()
    for entry in plugins:
        if not isinstance(entry, dict):
            error('plugins 每项必须是对象')
            continue
        for key in ('file', 'kind', 'key', 'sha256'):
            if not entry.get(key):
                error(f'插件条目缺少 {key}：{entry}')
        kind = str(entry.get('kind', '')).upper()
        if kind not in ('CONTRACT', 'INDUSTRY'):
            error(f'插件 kind 非法：{kind!r}')
        entry_file = Path(str(entry.get('file') or '')).name
        expected_prefix = 'contract_' if kind == 'CONTRACT' else 'industry_'
        if entry_file and not entry_file.startswith(expected_prefix):
            error(f'插件文件名必须 {expected_prefix}* 开头（{entry_file}）')
        if entry.get('key') in seen_keys:
            error(f'插件 key 重复：{entry.get("key")}')
        seen_keys.add(entry.get('key'))
        file_rel = entry.get('file')
        if not file_rel:
            continue
        plugin_path = _contained_path(root, file_rel)
        if plugin_path is None:
            error(f'插件路径越界：{file_rel}（必须是包内相对路径）')
            continue
        if not plugin_path.exists():
            error(f'插件文件不存在：{file_rel}')
            continue
        actual = sha256_file(plugin_path)
        if entry.get('sha256') != actual:
            error(f'{file_rel}: sha256 与 manifest 不一致（文件被改过后需重新 build）')
        validate_plugin(plugin_path, entry)

    listed = {str(entry.get('file', '')).replace('\\', '/') for entry in plugins}
    plugins_dir = root / 'plugins'
    if plugins_dir.is_dir():
        for path in sorted(plugins_dir.glob('*.py')):
            rel = path.relative_to(root).as_posix()
            if rel not in listed:
                warn(f'{rel} 未列入 manifest.plugins，导入时不会生效')

    sheets = manifest.get('sheets') or []
    if not isinstance(sheets, list):
        error('sheets 必须是列表')
        sheets = []
    for entry in sheets:
        if not isinstance(entry, dict) or not entry.get('file'):
            error('sheets 条目缺少 file')
            continue
        sheet_path = _contained_path(root, entry['file'])
        if sheet_path is None:
            error(f'表格路径越界：{entry["file"]}（必须是包内相对路径）')
            continue
        if not sheet_path.exists():
            error(f'表格不存在：{entry["file"]}')
            continue
        if entry.get('sha256') and entry['sha256'] != sha256_file(sheet_path):
            error(f'{entry["file"]}: sha256 与 manifest 不一致')
        validate_sheet(sheet_path, root, manifest)
    for key, label in (('dashboard', '仪表盘'), ('regionFields', '区域字段')):
        rel = manifest.get(key)
        if rel and _contained_path(root, rel) is None:
            error(f'{label}路径越界：{rel}（必须是包内相对路径）')
    return manifest


def validate_sheet(path: Path, root: Path, manifest: dict) -> None:
    if load_workbook is None:
        warn('未安装 openpyxl，跳过表格校验')
        return
    try:
        workbook = load_workbook(path, read_only=True)
    except Exception as exc:
        error(f'{path.name}: 无法读取：{exc}')
        return
    names = set(workbook.sheetnames)
    if path.name == 'industries.xlsx':
        if 'industries' not in names:
            error(f'{path.name}: 缺少 industries 工作表')
        else:
            headers = _headers(workbook['industries'])
            for col in ('industryKey', 'name', 'pluginFile'):
                if col not in headers:
                    error(f'{path.name}: industries 缺少列 {col}')
        industry_keys = {entry.get('key') for entry in manifest.get('plugins') or []
                         if str(entry.get('kind')).upper() == 'INDUSTRY'}
        if 'industries' in names:
            sheet = workbook['industries']
            headers = _headers(sheet)
            if 'industryKey' in headers and 'pluginFile' in headers:
                index_key = _column_index(sheet, 'industryKey')
                index_file = _column_index(sheet, 'pluginFile')
                for row in sheet.iter_rows(min_row=2, values_only=True):
                    key = row[index_key] if index_key < len(row) else None
                    file_rel = row[index_file] if index_file < len(row) else None
                    if key and industry_keys and key not in industry_keys:
                        error(f'{path.name}: 产业 {key} 没有对应的 INDUSTRY 插件')
                    if file_rel and not (root / str(file_rel)).exists():
                        error(f'{path.name}: pluginFile 不存在：{file_rel}')
        if 'fields' in names:
            headers = _headers(workbook['fields'])
            for col in ('industryKey', 'fieldKey', 'name', 'type', 'table'):
                if col not in headers:
                    error(f'{path.name}: fields 缺少列 {col}')
    elif path.name == 'contracts.xlsx':
        sheet = 'contracts' if 'contracts' in names else (
            workbook.sheetnames[0] if workbook.sheetnames else '')
        if not sheet:
            error(f'{path.name}: 没有工作表')
        else:
            headers = _headers(workbook[sheet])
            for col in ('contractTypeKey', 'name', 'partiesJSON', 'inputsJSON'):
                if col not in headers:
                    error(f'{path.name}: 缺少列 {col}')
            contract_keys = {entry.get('key') for entry in manifest.get('plugins') or []
                             if str(entry.get('kind')).upper() == 'CONTRACT'}
            if 'contractTypeKey' in headers:
                index_key = _column_index(workbook[sheet], 'contractTypeKey')
                for row in workbook[sheet].iter_rows(min_row=2, values_only=True):
                    key = row[index_key] if index_key < len(row) else None
                    if key and contract_keys and key not in contract_keys:
                        error(f'{path.name}: 合同类型 {key} 没有对应的 CONTRACT 插件')
    workbook.close()


def _column_index(worksheet, name: str) -> int:
    for index, value in enumerate(next(worksheet.iter_rows(min_row=1, max_row=1,
                                                           values_only=True), ())):
        if value == name:
            return index
    return 0


def _headers(worksheet) -> set[str]:
    for row in worksheet.iter_rows(min_row=1, max_row=1, values_only=True):
        return {str(value).strip() for value in row if value is not None}
    return set()


DASHBOARD_TYPES = {'number', 'gauge', 'table', 'text'}
DASHBOARD_AGGREGATES = {'sum', 'latest', 'average'}


def _validate_dashboard_components(where: str, components) -> None:
    if not isinstance(components, list):
        error(f'{where} 必须是数组')
        return
    for index, comp in enumerate(components):
        tag = f'{where}[{index}]'
        if not isinstance(comp, dict):
            error(f'{tag} 必须是对象')
            continue
        ctype = comp.get('type')
        if ctype not in DASHBOARD_TYPES:
            error(f'{tag}.type 必须是 {"|".join(sorted(DASHBOARD_TYPES))}')
        if not comp.get('title'):
            error(f'{tag}.title 不能为空')
        if ctype == 'text':
            continue
        bind = comp.get('bind')
        if not isinstance(bind, dict):
            error(f'{tag}.bind 必须是对象')
            continue
        if bind.get('table') not in ('entity', 'finance'):
            error(f'{tag}.bind.table 必须是 entity|finance')
        if not bind.get('fieldKey'):
            error(f'{tag}.bind.fieldKey 不能为空')
        if bind.get('aggregate', 'latest') not in DASHBOARD_AGGREGATES:
            error(f'{tag}.bind.aggregate 必须是 {"|".join(sorted(DASHBOARD_AGGREGATES))}')


def validate_dashboard(root: Path, manifest: dict) -> None:
    rel = str(manifest.get('dashboard') or 'dashboard.json')
    path = _contained_path(root, rel)
    if path is None:
        return
    if manifest.get('dashboard') and not path.exists():
        error(f'manifest 声明的仪表盘文件不存在：{rel}')
        return
    if not path.exists():
        return
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as exc:
        error(f'{rel}: JSON 解析失败：{exc}')
        return
    if not isinstance(doc, dict):
        error(f'{rel}: 顶层必须是对象')
        return
    _validate_dashboard_components(f'{rel}.components', doc.get('components'))
    industries = doc.get('industries')
    if industries is not None and not isinstance(industries, dict):
        error(f'{rel}.industries 必须是对象')
        return
    industry_keys = {entry.get('key') for entry in manifest.get('plugins') or []
                     if str(entry.get('kind')).upper() == 'INDUSTRY'}
    for key, section in (industries or {}).items():
        if not isinstance(section, dict):
            error(f'{rel}.industries.{key} 必须是对象')
            continue
        if industry_keys and key not in industry_keys:
            error(f'{rel}.industries.{key} 没有对应的 INDUSTRY 插件')
        _validate_dashboard_components(f'{rel}.industries.{key}.components',
                                       section.get('components'))
    ok(f'{rel} 仪表盘结构合法')


REGION_FIELD_TYPES = {'NUMBER', 'TEXT', 'BOOL', 'DATE'}


def validate_region_fields(root: Path, manifest: dict) -> None:
    rel = str(manifest.get('regionFields') or 'region-fields.json')
    path = _contained_path(root, rel)
    if path is None:
        return
    if manifest.get('regionFields') and not path.exists():
        error(f'manifest 声明的区域字段文件不存在：{rel}')
        return
    if not path.exists():
        return
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        error(f'{rel}: JSON 解析失败：{exc}')
        return
    specs = doc.get('fields') if isinstance(doc, dict) else doc
    if not isinstance(specs, list):
        error(f'{rel}: fields 必须是数组')
        return
    seen = set()
    for index, spec in enumerate(specs):
        where = f'{rel} fields[{index}]'
        if not isinstance(spec, dict):
            error(f'{where} 必须是对象')
            continue
        key = str(spec.get('key') or '').strip()
        if not re.match(r'^[A-Za-z0-9_]{1,64}$', key):
            error(f'{where}.key 只能包含字母/数字/下划线（1-64）')
        elif key in seen:
            error(f'{where}.key 重复：{key}')
        else:
            seen.add(key)
        if not str(spec.get('name') or '').strip():
            error(f'{where}.name 不能为空')
        field_type = str(spec.get('type') or spec.get('fieldType') or 'NUMBER').upper()
        if field_type not in REGION_FIELD_TYPES:
            error(f'{where}.type 必须是 {"|".join(sorted(REGION_FIELD_TYPES))}')
        if 'visible' in spec and not isinstance(spec.get('visible'), bool):
            error(f'{where}.visible 必须是布尔值')
        formula = str(spec.get('formula') or '').strip()
        if formula:
            if field_type != 'NUMBER':
                error(f'{where}.formula 只有 NUMBER 字段可以写')
            else:
                try:
                    import ast as _ast
                    _tree = _ast.parse(formula, mode='eval')
                except SyntaxError as exc:
                    error(f'{where}.formula 语法错误：{exc.msg}')
                else:
                    _funcs = {'IF', 'round', 'min', 'max', 'abs', 'sqrt', 'pow',
                              'log', 'ln', 'consumerDemand'}
                    _refs = {node.id for node in _ast.walk(_tree)
                             if isinstance(node, _ast.Name)} - _funcs
                    _unknown = sorted(_refs - {str(item.get('key') or '')
                                               for item in specs
                                               if isinstance(item, dict)})
                    if _unknown:
                        error(f'{where}.formula 引用了未定义区域字段 {_unknown}')
                    _graph = {str(item.get('key') or ''): set()
                              for item in specs if isinstance(item, dict)}
                    for item in specs:
                        if not isinstance(item, dict):
                            continue
                        _item_key = str(item.get('key') or '')
                        _formula = str(item.get('formula') or '').strip()
                        if not _item_key or not _formula:
                            continue
                        try:
                            _tree = _ast.parse(_formula, mode='eval')
                        except SyntaxError:
                            continue
                        _graph[_item_key] = {
                            node.id for node in _ast.walk(_tree)
                            if isinstance(node, _ast.Name)
                        } & set(_graph)
                    _state: dict[str, int] = {}
                    _stack: list[str] = []

                    def _visit(node_key: str, _state=_state, _stack=_stack,
                               _graph=_graph) -> list[str] | None:
                        if _state.get(node_key) == 1:
                            start = _stack.index(node_key)
                            return _stack[start:] + [node_key]
                        if _state.get(node_key) == 2:
                            return None
                        _state[node_key] = 1
                        _stack.append(node_key)
                        for dep in sorted(_graph.get(node_key) or []):
                            cycle = _visit(dep)
                            if cycle:
                                return cycle
                        _stack.pop()
                        _state[node_key] = 2
                        return None

                    _cycle = None
                    for _node_key in _graph:
                        _cycle = _visit(_node_key)
                        if _cycle:
                            break
                    if _cycle:
                        error(f'{rel} 区域字段公式循环引用：{" → ".join(_cycle)}')
    ok(f'{rel} 区域字段定义合法（{len(specs)} 个）')


def validate_optional_files(root: Path, manifest: dict) -> None:
    validate_dashboard(root, manifest)
    validate_region_fields(root, manifest)


def check_directory(root: Path) -> int:
    ERRORS.clear()
    WARNINGS.clear()
    print(f'校验包工程：{root}')
    manifest = validate_manifest(root)
    if manifest:
        validate_optional_files(root, manifest)
        ok(f'manifest.yaml：{len(manifest.get("plugins") or [])} 个插件、'
           f'{len(manifest.get("sheets") or [])} 张表')
    for message in WARNINGS:
        print(f'  ! {message}')
    if ERRORS:
        print('\n发现错误：')
        for message in ERRORS:
            print(f'  ✗ {message}')
        return 1
    print('\n校验通过 ✓')
    return 0


def extract_zip(zip_path: Path, target: Path) -> bool:
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            for name in names:
                dest = (target / name).resolve()
                if not dest.is_relative_to(target.resolve()):
                    error(f'压缩包含非法路径：{name}')
                    return False
            archive.extractall(target)
    except zipfile.BadZipFile as exc:
        error(f'不是合法的 zip：{exc}')
        return False
    return True


def cmd_check(args) -> int:
    source = Path(args.path).resolve()
    if source.is_dir():
        return check_directory(source)
    if source.is_file() and zipfile.is_zipfile(source):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            if not extract_zip(source, target):
                for message in ERRORS:
                    print(f'  ✗ {message}')
                return 1
            return check_directory(target)
    print(f'路径不是目录或 zip：{source}')
    return 1


# ---------------------------------------------------------------- 本地试跑（整包）
def _load_sdk_runner():
    """加载 tools/plugin-sdk 的 runner（优先已安装的 bcm_plugin_sdk）。"""
    try:
        from bcm_plugin_sdk import runner
        return runner
    except ImportError:
        pass
    sdk_dir = Path(__file__).resolve().parents[1] / 'plugin-sdk'
    if (sdk_dir / 'bcm_plugin_sdk' / 'runner.py').exists():
        sys.path.insert(0, str(sdk_dir))
        try:
            from bcm_plugin_sdk import runner
            return runner
        except ImportError as exc:
            print(f'加载插件 SDK 失败：{exc}')
            return None
    print('未找到 plugin-sdk：缺少 tools/plugin-sdk/bcm_plugin_sdk/runner.py，'
          '请先安装 SDK 或保留仓库里的 tools/plugin-sdk')
    return None


def _read_cases_file(path: Path) -> list[dict]:
    """整包用例：cases 中每项带 contract，或直接 {contractKey: [用例...]}。"""
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f'读取测试用例失败：{exc}') from exc

    cases: list[dict] = []
    if isinstance(doc, dict) and isinstance(doc.get('cases'), list):
        raw_cases = doc['cases']
    elif isinstance(doc, list):
        raw_cases = doc
    elif isinstance(doc, dict) and not any(
            key in doc for key in ('parties', 'inputs', 'fields', 'name', 'contract')):
        # 兼容 {"inventory_check_demo": [用例...], ...} 写法
        for key, value in doc.items():
            items = value if isinstance(value, list) else [value]
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError(f'用例 {key} 的每一项必须是对象')
                case = dict(item)
                case.setdefault('contract', key)
                cases.append(case)
        return cases
    elif isinstance(doc, dict):
        raw_cases = [doc]
    else:
        raise ValueError('测试用例必须是对象、对象数组、{"cases":[...]}，'
                         '或 {contractKey: [用例...]}')

    for index, item in enumerate(raw_cases):
        if not isinstance(item, dict):
            raise ValueError(f'cases[{index}] 必须是对象')
        cases.append(dict(item))
    return cases


def _group_cases(cases: list[dict]) -> tuple[dict[str, list[dict]], list[str]]:
    grouped: dict[str, list[dict]] = {}
    problems: list[str] = []
    for index, item in enumerate(cases, 1):
        case = dict(item)
        key = str(case.pop('contract', '') or case.pop('plugin', '') or '').strip()
        if not key:
            problems.append(f'第 {index} 个用例缺少 contract 字段，值应为合同插件 key')
            continue
        grouped.setdefault(key, []).append(case)
    return grouped, problems


def _test_directory(root: Path, args) -> int:
    status = check_directory(root)
    if status != 0:
        print('\n包结构校验未通过，未执行插件试跑')
        return status
    package_warnings = len(WARNINGS)

    manifest = yaml.safe_load((root / 'manifest.yaml').read_text(encoding='utf-8')) or {}
    entries = manifest.get('plugins') or []
    contracts = {
        str(entry.get('key')): entry for entry in entries
        if str(entry.get('kind', '')).upper() == 'CONTRACT'
    }
    industries = [
        entry for entry in entries if str(entry.get('kind', '')).upper() == 'INDUSTRY'
    ]
    if not args.case:
        print('\n未提供 --case：只完成包结构与静态校验，未执行合同插件 check/apply')
        print(f'合同插件：{len(contracts)} 个')
        for entry in contracts.values():
            print(f'  - {entry.get("key")}，版本 {entry.get("version") or "未标版本"}，'
                  f'文件 {entry.get("file") or ""}')
        print(f'产业插件：{len(industries)} 个')
        for entry in industries:
            print(f'  - {entry.get("key")}，版本 {entry.get("version") or "未标版本"}，'
                  f'文件 {entry.get("file") or ""}')
        print(f'包校验警告：{package_warnings} 条')
        return 1 if args.strict and package_warnings else 0

    case_path = Path(args.case)
    if not case_path.is_absolute() and not case_path.exists():
        alt = root / case_path
        if alt.exists():
            case_path = alt
    if not case_path.exists():
        print(f'测试用例文件不存在：{args.case}')
        return 1
    try:
        cases = _read_cases_file(case_path)
    except ValueError as exc:
        print(str(exc))
        return 1
    print(f'\n用例文件：{case_path}')
    print(f'用例总数：{len(cases)} 个')
    grouped, case_problems = _group_cases(cases)
    if case_problems:
        for problem in case_problems:
            print(f'  ✗ {problem}')
        return 1
    unknown = sorted(set(grouped) - set(contracts))
    if unknown:
        for key in unknown:
            print(f'  ✗ 用例指向未列入 manifest 的合同插件：{key}')
        return 1

    runner = _load_sdk_runner()
    if runner is None:
        return 1

    errors_count = 0
    check_failed = 0
    precheck_failed = 0
    runner_warning_count = 0
    executed_cases = 0
    missing_case_plugins: list[str] = []
    failed_check_cases: list[str] = []
    failed_precheck_cases: list[str] = []
    print('\n合同插件试跑：本地执行插件代码 check/apply 并模拟落账，不写入数据库')
    for key, entry in contracts.items():
        plugin_cases = grouped.get(key) or []
        print(f'\n合同插件 {key}')
        print(f'  名称：{entry.get("name") or ""}')
        print(f'  版本：{entry.get("version") or "未标版本"}')
        print(f'  文件：{entry.get("file") or ""}')
        print(f'  用例数：{len(plugin_cases)}')
        if not plugin_cases:
            print('  状态：未提供用例，跳过 check/apply')
            missing_case_plugins.append(key)
            continue
        try:
            plugin_path = _contained_path(root, entry.get('file'))
            if plugin_path is None:
                raise ValueError('插件路径越界')
            module = runner.load_plugin_local(plugin_path)
        except Exception as exc:  # noqa: BLE001
            print(f'  执行结果：加载插件失败：{exc}')
            errors_count += 1
            continue
        results = [runner.run_contract_case(module, case) for case in plugin_cases]
        executed_cases += len(results)
        print()
        print(runner.format_results(results))
        plugin_check_failed = 0
        plugin_precheck_failed = 0
        plugin_warnings = 0
        plugin_errors = 0
        for result in results:
            result_errors = result.get('errors') or []
            result_warnings = result.get('warnings') or []
            plugin_errors += len(result_errors)
            plugin_warnings += len(result_warnings)
            if not result['check']['passed']:
                plugin_check_failed += 1
                failed_check_cases.append(f'{key} / {result["caseName"]}')
            if (result.get('precheck') or {}).get('problems'):
                plugin_precheck_failed += 1
                failed_precheck_cases.append(f'{key} / {result["caseName"]}')
        errors_count += plugin_errors
        check_failed += plugin_check_failed
        precheck_failed += plugin_precheck_failed
        runner_warning_count += plugin_warnings
        print(
            f'插件汇总：用例 {len(results)} 个，check 通过 {len(results) - plugin_check_failed} 个，'
            f'check 未通过 {plugin_check_failed} 个，警告 {plugin_warnings} 条，'
            f'提交前校验未通过 {plugin_precheck_failed} 个，错误 {plugin_errors} 条'
        )

    if industries:
        print('\n产业插件静态校验：')
        for entry in industries:
            print(f'  - {entry.get("key")}，版本 {entry.get("version") or "未标版本"}，'
                  f'文件 {entry.get("file") or ""}')
    else:
        print('\n产业插件静态校验：无')

    warning_count = package_warnings + runner_warning_count + len(missing_case_plugins)
    print('\n整包试跑汇总：')
    print(f'  包目录：{root}')
    print(f'  包版本：{manifest.get("packageVersion") or ""}')
    print(f'  合同插件：{len(contracts)} 个')
    print(f'  产业插件：{len(industries)} 个')
    print(f'  用例文件：{case_path}')
    print(f'  用例总数：{len(cases)} 个')
    print(f'  已执行用例：{executed_cases} 个')
    print(f'  check 通过：{executed_cases - check_failed} 个')
    print(f'  check 未通过：{check_failed} 个')
    print(f'  提交前校验未通过：{precheck_failed} 个')
    print(f'  用例警告：{runner_warning_count} 条')
    print(f'  包校验警告：{package_warnings} 条')
    print(f'  错误：{errors_count} 条')
    print(f'  未提供用例的合同插件：{len(missing_case_plugins)} 个')
    if missing_case_plugins:
        for key in missing_case_plugins:
            print(f'    - {key}')
    if failed_check_cases:
        print('  check 未通过用例：')
        for item in failed_check_cases:
            print(f'    - {item}')
    if failed_precheck_cases:
        print('  提交前校验未通过用例：')
        for item in failed_precheck_cases:
            print(f'    - {item}')
    if errors_count or precheck_failed:
        return 1
    if args.strict and (check_failed or warning_count):
        return 1
    return 0


def cmd_test(args) -> int:
    source = Path(args.path).resolve()
    if source.is_dir():
        return _test_directory(source, args)
    if source.is_file() and zipfile.is_zipfile(source):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            if not extract_zip(source, target):
                for message in ERRORS:
                    print(f'  ✗ {message}')
                return 1
            return _test_directory(target, args)
    print(f'路径不是目录或 zip：{source}')
    return 1


# ---------------------------------------------------------------- 打包
def cmd_build(args) -> int:
    root = Path(args.directory).resolve()
    manifest_path = root / 'manifest.yaml'
    if not manifest_path.exists():
        print('缺少 manifest.yaml，请先 init')
        return 1
    manifest = yaml.safe_load(manifest_path.read_text(encoding='utf-8')) or {}
    for entry in manifest.get('plugins') or []:
        path = _contained_path(root, entry.get('file'))
        if path is not None and path.exists():
            entry['sha256'] = sha256_file(path)
    for entry in manifest.get('sheets') or []:
        path = _contained_path(root, entry.get('file'))
        if path is not None and path.exists():
            entry['sha256'] = sha256_file(path)
    manifest_path.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')

    status = check_directory(root)
    if status != 0:
        print('\n校验未通过，未打包')
        return status

    out = Path(args.out).resolve() if args.out else root.parent / f'{root.name}.zip'
    out.parent.mkdir(parents=True, exist_ok=True)
    # tests/ 是工坊/作者的本地试跑用例，不进比赛包（import 时会被当成未声明文件告警）
    exclude = {'.vscode', 'pyrightconfig.json', 'tests', '__pycache__'}
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob('*')):
            if not path.is_file():
                continue
            if any(part in exclude for part in path.relative_to(root).parts):
                continue
            archive.write(path, path.relative_to(root))
    print(f'\n已打包：{out}')
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if not argv:
        # 无参数：默认检查当前目录，比只打印 usage 更实用
        argv = ['check', '.']
    elif argv[0] not in ('init', 'check', 'test', 'build') and not argv[0].startswith('-'):
        # 直接传目录/zip：等价于 check <路径>
        argv = ['check', *argv]

    parser = argparse.ArgumentParser(
        description='比赛包工程工具：init / check / test / build；直接传路径等价于 check')
    sub = parser.add_subparsers(dest='command', required=True)
    init_parser = sub.add_parser('init', help='创建包工程脚手架')
    init_parser.add_argument('directory')
    check_parser = sub.add_parser('check', help='校验目录或 zip')
    check_parser.add_argument('path')
    test_parser = sub.add_parser('test', help='校验整包并按用例试跑全部合同插件，不写库')
    test_parser.add_argument('path')
    test_parser.add_argument('--case', '-c', help='整包测试用例 JSON')
    test_parser.add_argument('--strict', action='store_true',
                             help='check 未通过、存在警告或有合同插件未提供用例时返回非 0')
    build_parser = sub.add_parser('build', help='重算 sha256 并打包')
    build_parser.add_argument('directory')
    build_parser.add_argument('--out', help='输出 zip 路径')
    args = parser.parse_args(argv)
    if args.command == 'init':
        return cmd_init(args)
    if args.command == 'check':
        return cmd_check(args)
    if args.command == 'test':
        return cmd_test(args)
    if args.command == 'build':
        return cmd_build(args)
    return 1


if __name__ == '__main__':
    sys.exit(main())
