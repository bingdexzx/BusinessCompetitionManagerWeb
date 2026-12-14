"""AST 静态扫描：插件导入前拦截危险调用；import 默认采用模块白名单。

注意：这是纵深防御，不是安全沙箱。插件仍以服务账号权限在进程内执行，只应导入受信比赛包。
"""

import ast

from django.conf import settings

DEFAULT_ALLOWED_MODULES = {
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

DEFAULT_FORBIDDEN_MODULES = {
    'os', 'sys', 'subprocess', 'socket', 'ctypes', 'importlib', 'shutil',
    'pathlib', 'tempfile', 'signal', 'threading', 'multiprocessing',
    'webbrowser', 'requests', 'urllib', 'http', 'ftplib', 'telnetlib',
    # 文件/解释器/内省入口：插件只需要 math/random/datetime 这类纯计算模块
    'io', 'builtins', 'pty', 'platform', 'runpy', 'pkgutil', 'gc',
    'inspect', 'traceback', 'code', 'codeop',
    'pickle', 'django', 'apps', 'plugins_runtime', 'tkinter', '_tkinter',
}

DEFAULT_FORBIDDEN_NAMES = {
    'eval', 'exec', 'compile', '__import__', 'open', 'input', 'globals',
    'locals', 'vars', 'getattr', 'setattr', 'delattr', 'breakpoint',
    'memoryview', 'exit', 'quit',
    '__builtins__', '__loader__', '__spec__', '__package__',
}

DEFAULT_FORBIDDEN_ATTRS = {
    'system', 'popen', 'spawn', 'fork', 'execv', 'execve',
    'urlopen', 'create_connection', 'check_output', 'check_call',
    'f_globals', 'f_locals', 'gi_frame', 'tb_frame', 'cr_frame',
    '__subclasses__', '__bases__', '__mro__', '__globals__',
    '__builtins__', '__loader__', '__spec__', '__dict__',
    'f_back', 'f_code', '__class__', '__code__', '__closure__',
    '__getattribute__', '__reduce__', '__reduce_ex__',
    'sys', 'os', 'io', 'types', 'builtins', 'importlib', 'subprocess',
    'pathlib', 'codecs', 'decoder', 'encoder', 'scanner', '_os', '_random',
    '_collections_abc', '_sys', 'abc', '_casefix', '_compiler', '_constants',
    '_parser', '_sre', 'copyreg', 'enum', 'stdlib_re', 'warnings',
    'contextlib', 'operator', '_hashlib', 'functools', 're',
    'runner', 'validate', 'schema', 'regions', '_runtime',
    'validate_source', 'validate_file', 'load_plugin_local',
    'run_case_file', 'run_contract_case',
}

# 帧 / 生成器 / 代码对象的内省属性统一按前缀拒绝：不止拦已知的 gi_frame，
# 还覆盖 async generator 的 ag_frame、f_builtins、ag_code 等后续变体。
_FORBIDDEN_ATTR_PREFIXES = ('f_', 'gi_', 'cr_', 'ag_', 'co_', 'tb_')


def _is_forbidden_attr(name: str, bad_attrs: set) -> bool:
    return (
        name in bad_attrs
        or name.startswith('__')
        or name.startswith(_FORBIDDEN_ATTR_PREFIXES)
    )


def _config(name, default):
    return set(getattr(settings, name, default))


def scan(source: str, filename: str = '<plugin>') -> list:
    """扫描插件源码，返回问题列表（空 = 通过）。"""
    problems = []
    allowed_modules = _config('PLUGINS_ALLOWED_MODULES', DEFAULT_ALLOWED_MODULES)
    bad_modules = _config('PLUGINS_FORBIDDEN_MODULES', DEFAULT_FORBIDDEN_MODULES)
    bad_names = _config('PLUGINS_FORBIDDEN_NAMES', DEFAULT_FORBIDDEN_NAMES)
    bad_attrs = _config('PLUGINS_FORBIDDEN_ATTRS', DEFAULT_FORBIDDEN_ATTRS)

    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return [f'语法错误：{exc}']

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                root = name.split('.')[0]
                if name in FROM_ONLY_MODULES:
                    problems.append(
                        f'第 {node.lineno} 行：禁止直接 import {name}'
                        f'（请使用 from {name} import ...）')
                elif name not in allowed_modules or root in bad_modules:
                    problems.append(f'第 {node.lineno} 行：禁止导入模块 {alias.name}')
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                problems.append(f'第 {node.lineno} 行：禁止使用相对导入')
                continue
            module = node.module or ''
            root = module.split('.')[0]
            if module not in allowed_modules or root in bad_modules:
                problems.append(f'第 {node.lineno} 行：禁止导入模块 {node.module}')
                continue
            for alias in node.names:
                imported = alias.name
                if imported == '*':
                    problems.append(
                        f'第 {node.lineno} 行：禁止 from {module} import *')
                    continue
                if imported.startswith('_') or imported in bad_attrs:
                    problems.append(
                        f'第 {node.lineno} 行：禁止从 {module} 导入 {imported}')
                    continue
                if module == 'typing' and imported not in ALLOWED_TYPING_IMPORTS:
                    problems.append(
                        f'第 {node.lineno} 行：禁止从 typing 导入 {imported}')
                elif module == 'bcm_plugin_sdk' and imported in FORBIDDEN_SDK_IMPORTS:
                    problems.append(
                        f'第 {node.lineno} 行：禁止从 bcm_plugin_sdk 导入开发接口 {imported}')
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in bad_names:
                problems.append(f'第 {node.lineno} 行：禁止调用 {func.id}()')
            if isinstance(func, ast.Attribute) and _is_forbidden_attr(func.attr, bad_attrs):
                problems.append(f'第 {node.lineno} 行：禁止调用属性 {func.attr}()')
        elif isinstance(node, ast.Attribute):
            if _is_forbidden_attr(node.attr, bad_attrs):
                problems.append(f'第 {node.lineno} 行：禁止访问属性 {node.attr}')
        elif isinstance(node, ast.Name):
            if node.id in bad_names and isinstance(node.ctx, ast.Load):
                problems.append(f'第 {node.lineno} 行：禁止引用 {node.id}')
    return problems
