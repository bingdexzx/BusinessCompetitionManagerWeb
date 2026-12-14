#!/usr/bin/env python3
"""校验 SDK 运行时副本，以及 SDK/package-tools/服务端校验规则是否一致（CI/提交前用）。

退出码：0 = 一致；1 = 有差异（需要执行 sync_runtime.py）。
"""

from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'BusinessCompetitionManagerWeb' / 'plugins_runtime'
SDK = Path(__file__).resolve().parent / 'bcm_plugin_sdk' / '_runtime'
SDK_VALIDATE = Path(__file__).resolve().parent / 'bcm_plugin_sdk' / 'validate.py'
PACKAGE_TOOLS = ROOT / 'tools' / 'package-tools' / 'package_tools.py'
SERVER_GUARD = RUNTIME / 'ast_guard.py'


def normalized(path: Path) -> str:
    text = path.read_text(encoding='utf-8').replace('\r\n', '\n')
    return text.replace('from plugins_runtime import ops', 'from . import ops')


def set_constant(path: Path, name: str):
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id == name:
                try:
                    return ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    return None
    return None


def main() -> int:
    drift = []
    for name in ('api.py', 'ops.py'):
        source = RUNTIME / name
        target = SDK / name
        if not target.exists():
            drift.append(f'{name}: SDK 里缺失')
            continue
        if hashlib.sha256(normalized(source).encode()).digest() != \
                hashlib.sha256(normalized(target).encode()).digest():
            drift.append(f'{name}: 与运行时不一致')

    # 校验规则分散在 SDK / package-tools / 服务端，但必须保持一致。
    rule_checks = (
        ('模块白名单',
         [(SDK_VALIDATE, 'ALLOWED_MODULES'),
          (PACKAGE_TOOLS, 'ALLOWED_MODULES'),
          (SERVER_GUARD, 'DEFAULT_ALLOWED_MODULES')]),
        ('仅 from 导入模块', [
            (SDK_VALIDATE, 'FROM_ONLY_MODULES'),
            (PACKAGE_TOOLS, 'FROM_ONLY_MODULES'),
            (SERVER_GUARD, 'FROM_ONLY_MODULES'),
        ]),
        ('typing 导入白名单', [
            (SDK_VALIDATE, 'ALLOWED_TYPING_IMPORTS'),
            (PACKAGE_TOOLS, 'ALLOWED_TYPING_IMPORTS'),
            (SERVER_GUARD, 'ALLOWED_TYPING_IMPORTS'),
        ]),
        ('SDK 开发接口黑名单', [
            (SDK_VALIDATE, 'FORBIDDEN_SDK_IMPORTS'),
            (PACKAGE_TOOLS, 'FORBIDDEN_SDK_IMPORTS'),
            (SERVER_GUARD, 'FORBIDDEN_SDK_IMPORTS'),
        ]),
        ('禁用名称', [
            (SDK_VALIDATE, 'FORBIDDEN_CALLS'),
            (PACKAGE_TOOLS, 'FORBIDDEN_CALLS'),
            (SERVER_GUARD, 'DEFAULT_FORBIDDEN_NAMES'),
        ]),
        ('禁用属性', [
            (SDK_VALIDATE, 'FORBIDDEN_ATTRS'),
            (PACKAGE_TOOLS, 'FORBIDDEN_ATTRS'),
            (SERVER_GUARD, 'DEFAULT_FORBIDDEN_ATTRS'),
        ]),
    )
    for label, specs in rule_checks:
        values = []
        missing = False
        for path, name in specs:
            value = set_constant(path, name)
            if not isinstance(value, (set, frozenset)):
                drift.append(f'{label}: {path.relative_to(ROOT)} 缺少或无法解析 {name}')
                missing = True
                continue
            values.append(frozenset(value))
        if not missing and len(set(values)) != 1:
            drift.append(f'{label}: SDK / package-tools / 服务端不一致')

    if drift:
        print('SDK 与运行时/校验规则不同步：')
        for item in drift:
            print(' -', item)
        print('API 差异执行：python tools/plugin-sdk/sync_runtime.py；校验规则请手动对齐三处')
        return 1
    print('SDK 与运行时一致')
    return 0


if __name__ == '__main__':
    sys.exit(main())
