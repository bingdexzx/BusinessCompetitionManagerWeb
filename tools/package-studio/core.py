"""比赛包工坊核心：直接读写本地比赛包目录，不依赖 BCM 后端/数据库。"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / 'tools'
for extra in (str(TOOLS / 'package-tools'), str(TOOLS / 'plugin-sdk')):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import package_tools

logger = logging.getLogger(__name__)

TEMPLATES = TOOLS / 'plugin-sdk' / 'templates'
TEST_FILE = 'tests/cases.json'

class StudioError(Exception):
    pass


def _root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (REPO / path).resolve()
    return path


def package_path(root: str | Path, rel: str | Path, label: str = '文件') -> Path:
    """把 manifest/用例里的相对路径解析到包内；拒绝绝对路径和 ``..`` 越界。"""
    root = _root(root).resolve()
    text = str(rel or '').strip()
    if not text:
        raise StudioError(f'{label}路径为空')
    candidate = Path(text)
    if candidate.is_absolute() or candidate.drive or candidate.anchor:
        raise StudioError(f'{label}必须是比赛包内的相对路径：{text}')
    target = (root / candidate).resolve()
    if target == root or root not in target.parents:
        raise StudioError(f'{label}路径越界：{text}')
    return target


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


INTEGRITY_LABELS = {
    0x1000: 'low',
    0x2000: 'medium',
    0x3000: 'high',
    0x4000: 'system',
}
INTEGRITY_TEXT = {
    'low': '低完整性（不能新建文件夹）',
    'medium': '中完整性（可写用户目录）',
    'high': '高完整性（管理员）',
    'system': '系统完整性',
    'unknown': '完整性未知',
}


def _integrity_from_token() -> str:
    """用 Win32 令牌查询当前进程的完整性级别。"""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.GetSidSubAuthorityCount.argtypes = [wintypes.LPVOID]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [wintypes.LPVOID, wintypes.DWORD]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    token_type = 25  # TokenIntegrityLevel
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return 'unknown'
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(
            token, token_type, None, 0, ctypes.byref(size))
        if size.value <= 0:
            return 'unknown'
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
                token, token_type, buffer, size, ctypes.byref(size)):
            return 'unknown'
        # TOKEN_MANDATORY_LABEL { SID_AND_ATTRIBUTES Label; }：首字段就是 SID 指针
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        count = advapi32.GetSidSubAuthorityCount(ctypes.c_void_p(sid))
        if not count or not count.contents.value:
            return 'unknown'
        authority = advapi32.GetSidSubAuthority(
            ctypes.c_void_p(sid), count.contents.value - 1)
        if not authority:
            return 'unknown'
        return INTEGRITY_LABELS.get(authority.contents.value, 'unknown')
    finally:
        kernel32.CloseHandle(token)


def _integrity_from_whoami() -> str:
    """令牌查询失败时的兜底：按完整性 SID 解析 whoami /groups（与语言无关）。"""
    proc = subprocess.run(
        ['whoami', '/groups'], capture_output=True, text=True,
        encoding='utf-8', errors='replace', check=False)
    text = proc.stdout or ''
    for rid, level in INTEGRITY_LABELS.items():
        sid = f'S-1-16-{rid}'
        if sid in text:
            return level
    return 'unknown'


def integrity_level() -> str:
    """当前进程的 Windows 完整性级别：low/medium/high/system/unknown。

    这是「有没有写权限」的真正判据：UAC 关闭时 `IsUserAnAdmin()` 可能返回 True，
    而进程其实跑在低完整性级别（例如被 DSH 沙箱拉起），此时桌面等目录一律拒绝写入。
    """
    if os.name != 'nt':
        return 'unknown'
    for probe in (_integrity_from_token, _integrity_from_whoami):
        try:
            level = probe()
        except Exception:
            logger.debug('完整性级别探测失败：%s', probe.__name__, exc_info=True)
            continue
        if level != 'unknown':
            return level
    return 'unknown'


def is_low_integrity() -> bool:
    return integrity_level() == 'low'


def privilege_summary() -> str:
    level = integrity_level()
    return f'完整性级别：{INTEGRITY_TEXT.get(level, level)}'


def create_package_folder(parent: str | Path, name: str) -> str:
    """在 parent 下创建名为 name 的比赛包文件夹（由工具自己创建，不依赖系统对话框）。"""
    base = _root(parent)
    folder = (name or '').strip()
    if not folder:
        raise StudioError('文件夹名不能为空')
    if re.search(r'[\\/:*?"<>|\x00-\x1f]', folder) or folder in ('.', '..'):
        raise StudioError(f'文件夹名不合法：{folder}')
    target = base / folder
    if target.exists() and target.is_dir() and any(target.iterdir()):
        raise StudioError(f'目录已存在且非空：{target}')
    if target.exists() and not target.is_dir():
        raise StudioError(f'同名文件已存在：{target}')
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StudioError(
            f'无法创建文件夹：{target}（{exc}）\n{privilege_summary()}\n'
            '请换一个可写目录，或使用工坊顶部「提权重启」后再试。') from exc
    return str(target)


def _read_manifest(root: Path) -> dict:
    path = root / 'manifest.yaml'
    if not path.exists():
        raise StudioError('目录里没有 manifest.yaml，请先创建比赛包或导入 zip')
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception as exc:
        raise StudioError(f'manifest.yaml 解析失败：{exc}') from exc
    if not isinstance(data, dict):
        raise StudioError('manifest.yaml 顶层必须是对象')
    return data


def validate_manifest_paths(root: Path, manifest: dict) -> None:
    """manifest 引用的文件必须都在比赛包目录内。"""
    for entry in manifest.get('plugins') or []:
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get('file') or '').strip()
        if rel:
            package_path(root, rel, '插件')
    for entry in manifest.get('sheets') or []:
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get('file') or '').strip()
        if rel:
            package_path(root, rel, '表格')
    for key, label in (('dashboard', '仪表盘'), ('regionFields', '区域字段')):
        rel = str(manifest.get(key) or '').strip()
        if rel:
            package_path(root, rel, label)


def _write_manifest(root: Path, manifest: dict) -> None:
    import yaml

    (root / 'manifest.yaml').write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')


def summary(root: Path) -> dict:
    root = _root(root)
    manifest = _read_manifest(root)
    validate_manifest_paths(root, manifest)
    plugins = []
    for entry in manifest.get('plugins') or []:
        rel = str(entry.get('file') or '')
        path = package_path(root, rel, '插件') if rel else None
        plugins.append({
            **entry,
            'exists': bool(path and path.exists()),
            'actualSha256': _sha(path) if path and path.exists() else '',
        })
    sheet_files = sorted(
        str(p.relative_to(root)).replace('\\', '/')
        for p in (root / 'sheets').glob('*.xlsx')
    ) if (root / 'sheets').is_dir() else []
    return {
        'path': str(root),
        'manifest': manifest,
        'plugins': plugins,
        'sheetFiles': sheet_files,
        'hasDashboard': (root / str(manifest.get('dashboard') or 'dashboard.json')).exists(),
        'hasRegionFields': (root / str(manifest.get('regionFields') or 'region-fields.json')).exists(),
    }


def open_workspace(path: str | Path) -> dict:
    root = _root(path)
    if not root.is_dir():
        raise StudioError(f'目录不存在：{root}')
    return summary(root)


def create_workspace(path: str | Path) -> dict:
    root = _root(path)
    if root.exists() and not root.is_dir():
        raise StudioError(f'路径不是目录：{root}')
    if root.exists() and any(root.iterdir()):
        raise StudioError(f'目录非空，拒绝覆盖：{root}')
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / '.bcm_studio_write_test'
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = package_tools.cmd_init(argparse.Namespace(directory=str(root)))
        if code != 0:
            raise StudioError(out.getvalue().strip() or '创建失败')
        _strip_contracts_sheet(root)
        return summary(root)
    except StudioError:
        raise
    except OSError as exc:
        raise StudioError(
            f'目录不可写或无法创建：{root}（{exc}）\n{privilege_summary()}\n'
            '请换一个目录，或使用工坊顶部「提权重启」后再试。') from exc


MAX_ZIP_FILES = 5000
MAX_ZIP_UNCOMPRESSED = 500 * 1024 * 1024


def _extract_zip(zip_path: Path, target: Path) -> None:
    if target.exists() and any(target.iterdir()):
        raise StudioError(f'目标目录非空，请换一个目录：{target}')
    if not zip_path.is_file() or not zipfile.is_zipfile(zip_path):
        raise StudioError(f'不是合法 zip：{zip_path}')
    with tempfile.TemporaryDirectory() as tmp:
        extract = Path(tmp) / 'extract'
        extract.mkdir()
        with zipfile.ZipFile(zip_path) as archive:
            members = archive.infolist()
            if len(members) > MAX_ZIP_FILES:
                raise StudioError(
                    f'压缩包文件数 {len(members)} 超过上限 {MAX_ZIP_FILES}')
            total_size = sum(member.file_size for member in members)
            if total_size > MAX_ZIP_UNCOMPRESSED:
                raise StudioError(
                    f'压缩包解压后 {total_size // 1024 // 1024}MB，超过上限 '
                    f'{MAX_ZIP_UNCOMPRESSED // 1024 // 1024}MB')
            for member in archive.infolist():
                if (member.external_attr >> 16) & 0o170000 == 0o120000:
                    raise StudioError(f'压缩包含符号链接，已拒绝：{member.filename}')
                dest = (extract / member.filename).resolve()
                if dest != extract and extract not in dest.parents:
                    raise StudioError(f'压缩包含非法路径：{member.filename}')
            archive.extractall(extract)
        if not (extract / 'manifest.yaml').exists():
            raise StudioError('zip 根目录缺少 manifest.yaml')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(extract, target, dirs_exist_ok=True)


def import_zip(zip_path: str | Path, target: str | Path) -> dict:
    root = _root(target)
    _extract_zip(Path(zip_path).expanduser().resolve(), root)
    return summary(root)


def save_manifest(path: str | Path, manifest: dict) -> dict:
    root = _root(path)
    validate_manifest_paths(root, manifest)
    _write_manifest(root, manifest)
    return summary(root)


def _plugin_constants(source: str) -> dict:
    """解析插件源码里的常量（支持 SDK 构造函数），拿不到就返回空。"""
    import ast

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    try:
        from bcm_plugin_sdk.validate import _literal_constants  # type: ignore
    except Exception:
        return {}
    try:
        return _literal_constants(tree) or {}
    except Exception:
        return {}


def plugin_catalog(path: str | Path) -> dict:
    """汇总比赛包里插件暴露的「可选项」：产业字段、合同角色/输入项、分组。

    供可视化编辑器把「字段键 / 条件字段 / 分组」等换成下拉框。
    """
    root = _root(path)
    result: dict = {
        'industries': [], 'contracts': [], 'fields': [],
        'entityFields': [], 'financeFields': [], 'groups': [], 'tableLabels': {},
    }
    if not (root / 'manifest.yaml').exists():
        return result
    manifest = _read_manifest(root)
    for entry in manifest.get('plugins') or []:
        rel = str(entry.get('file') or '')
        if not rel:
            continue
        try:
            target = package_path(root, rel, '插件')
        except StudioError:
            continue
        if not target.is_file():
            continue
        constants = _plugin_constants(target.read_text(encoding='utf-8'))
        if not constants:
            continue
        if 'INDUSTRY_KEY' in constants:
            fields = []
            for field in constants.get('FIELDS') or []:
                if not isinstance(field, dict) or not field.get('key'):
                    continue
                table = str(field.get('table') or 'entity')
                fields.append({
                    'key': str(field['key']),
                    'name': str(field.get('name') or field['key']),
                    'type': str(field.get('type') or 'NUMBER'),
                    'table': table,
                    'group': str(field.get('group') or ''),
                    'formula': str(field.get('formula') or ''),
                    'industryKey': str(constants.get('INDUSTRY_KEY') or ''),
                    'industryName': str(constants.get('INDUSTRY_NAME') or ''),
                    'file': rel,
                })
            result['industries'].append({
                'key': str(constants.get('INDUSTRY_KEY') or ''),
                'name': str(constants.get('INDUSTRY_NAME') or ''),
                'fields': fields,
                'file': rel,
            })
        elif 'CONTRACT_KEY' in constants:
            result['contracts'].append({
                'key': str(constants.get('CONTRACT_KEY') or ''),
                'name': str(constants.get('CONTRACT_NAME') or ''),
                'roles': [str(r.get('role')) for r in (constants.get('PARTY_ROLES') or [])
                          if isinstance(r, dict) and r.get('role')],
                'inputs': [{'key': str(f.get('key')), 'label': str(f.get('label') or ''),
                            'type': str(f.get('type') or '')}
                           for f in (constants.get('INPUT_SCHEMA') or [])
                           if isinstance(f, dict) and f.get('key')],
                'file': rel,
            })
    groups: list[str] = []
    for industry in result['industries']:
        for field in industry['fields']:
            result['fields'].append(field)
            bucket = 'financeFields' if field['table'] == 'finance' else 'entityFields'
            result[bucket].append(field)
            if field['group'] and field['group'] not in groups:
                groups.append(field['group'])
    result['groups'] = groups
    return result


def list_plugins(path: str | Path) -> list[dict]:
    root = _root(path)
    manifest = _read_manifest(root)
    entries = {str(e.get('file')): e for e in manifest.get('plugins') or []}
    result = []
    folder = root / 'plugins'
    if folder.is_dir():
        for plugin in sorted(folder.glob('*.py')):
            rel = str(plugin.relative_to(root)).replace('\\', '/')
            try:
                target = package_path(root, rel, '插件')
            except StudioError:
                continue
            if not target.is_file():
                continue
            result.append({
                'file': rel,
                'content': target.read_text(encoding='utf-8'),
                'sha256': _sha(target),
                'manifest': entries.get(rel),
            })
    return result


def _validate_plugin_key(key: str) -> str:
    """插件 key 会进文件名（industry_<key>.py），只拦文件名非法字符。"""
    key = (key or '').strip()
    if not key:
        raise StudioError('插件 key 不能为空')
    if len(key) > 64:
        raise StudioError('插件 key 不能超过 64 个字符')
    if key in ('.', '..') or re.search(r'[\\/:*?"<>|\x00-\x1f]', key):
        raise StudioError('插件 key 不能包含 \\ / : * ? " < > | 等文件名非法字符')
    return key


def _check_plugin_key_free(root: Path, key: str) -> None:
    """manifest 里的 key 全局唯一（合同/产业同名 key 也算冲突）。"""
    if not (root / 'manifest.yaml').exists():
        return
    manifest = _read_manifest(root)
    for entry in manifest.get('plugins') or []:
        if str(entry.get('key')) == key:
            raise StudioError(f'插件 key 已被占用：{key}（{entry.get("file")}）')


def _register_plugin(root: Path, rel: str, kind: str, key: str, name: str,
                     target: Path) -> None:
    manifest = _read_manifest(root)
    manifest.setdefault('plugins', []).append({
        'file': rel, 'kind': kind, 'key': key,
        'name': name.strip() or key, 'version': '1.0.0',
        'sha256': _sha(target),
    })
    _write_manifest(root, manifest)


def write_plugin_source(path: str | Path, kind: str, key: str, name: str,
                        source: str, *, overwrite: bool = False,
                        rel_path: str | None = None) -> str:
    """把可视化生成的插件源码写进 plugins/ 并登记 manifest。

    ``overwrite=True`` 用于可视化编辑已有插件：写入 ``rel_path``（默认按 key 推导的路径），
    保留原 file/版本号，只更新 name/sha256。
    """
    root = _root(path)
    kind = kind.upper()
    if kind not in ('CONTRACT', 'INDUSTRY'):
        raise StudioError('kind 必须是 CONTRACT 或 INDUSTRY')
    key = _validate_plugin_key(key)
    prefix = 'contract' if kind == 'CONTRACT' else 'industry'
    rel = rel_path or f'plugins/{prefix}_{key}.py'
    target = package_path(root, rel, '插件')
    plugins_root = (root.resolve() / 'plugins')
    if plugins_root not in target.parents:
        raise StudioError('插件必须位于 plugins/ 目录下')
    if target.exists() and not overwrite:
        raise StudioError(f'插件已存在：{rel}')
    if overwrite and not target.exists():
        raise StudioError(f'要覆盖的插件不存在：{rel}')
    if not overwrite:
        _check_plugin_key_free(root, key)
    problems = _validate_plugin_source(source, rel)
    if problems:
        raise StudioError('生成的插件未通过静态校验：\n' + '\n'.join(problems))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding='utf-8')
    if overwrite:
        _update_plugin_registration(root, rel, kind, key, name, target)
    else:
        _register_plugin(root, rel, kind, key, name, target)
    return rel


def _update_plugin_registration(root: Path, rel: str, kind: str, key: str,
                                name: str, target: Path) -> None:
    """覆盖保存：更新 manifest 里同 file 的条目（保留 version 等字段）。"""
    manifest = _read_manifest(root)
    for entry in manifest.get('plugins') or []:
        if str(entry.get('file')) == rel:
            entry['kind'] = kind
            entry['key'] = key
            entry['name'] = name.strip() or key
            entry['sha256'] = _sha(target)
            _write_manifest(root, manifest)
            return
    _register_plugin(root, rel, kind, key, name, target)


def _validate_plugin_source(source: str, name: str) -> list[str]:
    """用 plugin-sdk 的静态校验卡住结构错误（拿不到 SDK 时跳过）。"""
    try:
        from bcm_plugin_sdk.validate import validate_source  # type: ignore
    except Exception:
        return []
    try:
        return validate_source(source, name)
    except Exception as exc:
        return [f'校验器异常：{exc}']


def save_plugin(path: str | Path, file: str, content: str) -> None:
    root = _root(path).resolve()
    target = package_path(root, file, '插件')
    if (root / 'plugins') not in target.parents or target.suffix != '.py':
        raise StudioError('插件必须位于 plugins/ 目录下的 .py 文件')
    target.write_text(content, encoding='utf-8')
    manifest = _read_manifest(root)
    for entry in manifest.get('plugins') or []:
        if str(entry.get('file')) == file:
            entry['sha256'] = _sha(target)
            break
    _write_manifest(root, manifest)


def delete_plugin(path: str | Path, file: str) -> None:
    root = _root(path).resolve()
    target = package_path(root, file, '插件')
    if (root / 'plugins') not in target.parents or target.suffix != '.py':
        raise StudioError('只能删除 plugins/ 下的 .py')
    target.unlink(missing_ok=True)
    manifest = _read_manifest(root)
    manifest['plugins'] = [
        e for e in manifest.get('plugins') or [] if str(e.get('file')) != file
    ]
    _write_manifest(root, manifest)


def read_text(path: str | Path, file: str) -> tuple[str, bool]:
    root = _root(path).resolve()
    target = package_path(root, file, '文件')
    if not target.exists():
        return '', False
    return target.read_text(encoding='utf-8'), True


def write_text(path: str | Path, file: str, content: str) -> None:
    root = _root(path).resolve()
    target = package_path(root, file, '文件')
    if target.suffix == '.json':
        try:
            json.loads(content or '{}')
        except ValueError as exc:
            raise StudioError(f'JSON 不合法：{exc}') from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')


def _normalize_test_case_document(doc) -> list[dict]:
    """把测试文件（cases 列表 / 对象数组 / 单对象 / 合同分组）统一成用例列表。"""
    if isinstance(doc, list):
        raw = doc
    elif isinstance(doc, dict) and isinstance(doc.get('cases'), list):
        raw = doc['cases']
    elif isinstance(doc, dict) and doc and any(
            key in doc for key in ('parties', 'inputs', 'fields', 'name', 'contract')):
        raw = [doc]
    elif isinstance(doc, dict) and doc:
        raw = []
        for key, value in doc.items():
            items = value if isinstance(value, list) else [value]
            for item in items:
                if not isinstance(item, dict):
                    raise StudioError(f'测试用例分组 {key} 的每一项必须是对象')
                case = dict(item)
                case.setdefault('contract', key)
                raw.append(case)
    else:
        raw = []
    cases = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise StudioError(f'测试用例第 {index} 项必须是对象')
        cases.append(dict(item))
    return cases


def read_test_cases(path: str | Path) -> list[dict]:
    """读取工作区的 tests/cases.json；不存在返回空列表。"""
    root = _root(path)
    content, exists = read_text(root, TEST_FILE)
    if not exists or not content.strip():
        return []
    content = content.lstrip('\ufeff')
    try:
        doc = json.loads(content)
    except ValueError as exc:
        raise StudioError(f'测试文件 JSON 不合法：{exc}') from exc
    return _normalize_test_case_document(doc)


def write_test_cases(path: str | Path, cases: list[dict]) -> None:
    if not isinstance(cases, list) or not all(isinstance(case, dict) for case in cases):
        raise StudioError('测试用例必须是对象数组')
    write_text(_root(path), TEST_FILE,
               json.dumps({'cases': cases}, ensure_ascii=False, indent=2))


def _cell(value):
    from datetime import date, datetime, time
    from decimal import Decimal

    if value is None:
        return ''
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def read_workbook(path: Path) -> dict:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    result = {}
    for worksheet in workbook.worksheets:
        raw = list(worksheet.iter_rows(values_only=True))
        headers = [('' if v is None else str(v)) for v in (raw[0] if raw else [])]
        rows = []
        for row in raw[1:]:
            if all(v is None or str(v).strip() == '' for v in row):
                continue
            values = [_cell(v) for v in row]
            rows.append(values + [''] * max(0, len(headers) - len(values)))
        result[worksheet.title] = {'headers': headers, 'rows': rows}
    workbook.close()
    return result


PACKAGE_SHEET_FILES = ('industries.xlsx', 'contracts.xlsx')


def list_sheets(path: str | Path) -> list[dict]:
    """读取比赛包表格：``sheets/*.xlsx``，并兼容放在包根的 industries/contracts。"""
    root = _root(path)
    files = []
    folder = root / 'sheets'
    if folder.is_dir():
        for file in sorted(folder.glob('*.xlsx')):
            rel = f'sheets/{file.name}'
            try:
                target = package_path(root, rel, '表格')
                if not target.is_file():
                    continue
                files.append({
                    'file': rel,
                    'sheets': read_workbook(target),
                })
            except Exception as exc:
                files.append({'file': rel, 'error': str(exc), 'sheets': {}})
    present = {entry['file'] for entry in files}
    for name in PACKAGE_SHEET_FILES:
        if f'sheets/{name}' in present or not (root / name).is_file():
            continue
        try:
            target = package_path(root, name, '表格')
            if not target.is_file():
                continue
            files.append({'file': name, 'sheets': read_workbook(target)})
        except Exception as exc:
            files.append({'file': name, 'error': str(exc), 'sheets': {}})
    return files


_ILLEGAL_CELL_CHARS = re.compile(r'[\000-\010\013-\037]')


def _write_cell(worksheet, row: int, column: int, value):
    """写单元格：去掉 Excel 非法控制字符；以 = 开头的文本按字符串写（不当公式）。"""
    if isinstance(value, str):
        value = _ILLEGAL_CELL_CHARS.sub('', value)
    cell = worksheet.cell(row=row, column=column)
    cell.value = value
    if isinstance(value, str) and value.startswith('='):
        cell.data_type = 's'
    return cell


def save_sheet(path: str | Path, file: str, sheet: str,
               headers: list, rows: list[list]) -> None:
    from openpyxl import Workbook, load_workbook

    root = _root(path)
    target = (root / file).resolve()
    if root not in target.parents or target.suffix != '.xlsx':
        raise StudioError('只支持比赛包目录下的 .xlsx')
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook = load_workbook(target) if target.exists() else Workbook()
    if not target.exists():
        workbook.remove(workbook.active)
    existing = workbook[sheet] if sheet in workbook.sheetnames else None
    same_headers = False
    if existing is not None:
        first = [('' if cell.value is None else str(cell.value).strip())
                 for cell in next(existing.iter_rows(min_row=1, max_row=1), [])]
        same_headers = first[:len(headers)] == [str(item) for item in headers]
    if existing is not None and same_headers:
        # 列一致时就地改值，保留原表的格式/列宽
        worksheet = existing
        for index, row in enumerate(rows, start=2):
            for column, value in enumerate(row, start=1):
                _write_cell(worksheet, index, column, value)
        total = len(worksheet[1])
        for index in range(len(rows) + 2, worksheet.max_row + 1):
            for column in range(1, total + 1):
                _write_cell(worksheet, index, column, None)
    else:
        if sheet in workbook.sheetnames:
            del workbook[sheet]
        worksheet = workbook.create_sheet(sheet)
        for column, value in enumerate(headers, start=1):
            _write_cell(worksheet, 1, column, value)
        for index, row in enumerate(rows, start=2):
            for column, value in enumerate(row, start=1):
                _write_cell(worksheet, index, column, value)
    workbook.save(target)


def repair_permissions(path: str | Path) -> str:
    """Windows：授予当前用户对当前比赛包目录的完全控制。

    只接受包含 manifest.yaml 的比赛包目录，不修改系统级 Defender 配置。
    """
    if os.name != 'nt':
        raise StudioError('只有 Windows 需要修复目录权限')
    target = _root(path).resolve()
    if not target.is_dir() or not (target / 'manifest.yaml').is_file():
        raise StudioError(f'只能修复比赛包目录（需要 manifest.yaml）：{target}')

    who = subprocess.run(
        ['whoami'], capture_output=True, text=True, check=False).stdout.strip()
    if not who:
        raise StudioError('无法确定当前 Windows 用户（whoami 失败）')

    logs: list[str] = []

    def run(command: list[str]) -> int:
        proc = subprocess.run(
            command, capture_output=True, text=True,
            encoding='utf-8', errors='replace', check=False)
        logs.append('$ ' + ' '.join(command))
        logs.append((proc.stdout or '') + (proc.stderr or ''))
        return proc.returncode

    grant = f'{who}:(OI)(CI)F'
    run(['icacls', str(target), '/grant', grant, '/T', '/C'])
    # 如果目录属于其他人，先接管所有权，再授权。
    probe = target / '.bcm_studio_write_test'
    try:
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
    except OSError:
        run(['takeown', '/F', str(target), '/R', '/D', 'Y'])
        run(['icacls', str(target), '/grant', grant, '/T', '/C'])

    try:
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        return '\n'.join(logs) + '\n\n目录权限修复完成。'
    except OSError as exc:
        raise StudioError(
            '权限修复后仍不可写：' + str(exc) + '\n\n' + '\n'.join(logs)) from exc


def validate(path: str | Path) -> tuple[bool, str]:
    root = _root(path)
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        code = package_tools.check_directory(root)
    return code == 0, out.getvalue()


def test_contract_case(path: str | Path, contract_key: str,
                       case: dict) -> tuple[bool, str]:
    """只运行一个合同用例，返回 (无执行错误, 详细输出)。"""
    root = _root(path)
    manifest = _read_manifest(root)
    entry = next((
        item for item in manifest.get('plugins') or []
        if str(item.get('kind') or '').upper() == 'CONTRACT'
        and str(item.get('key') or '') == contract_key
    ), None)
    if entry is None:
        return False, f'找不到合同插件：{contract_key}'
    try:
        plugin_path = package_path(root, str(entry.get('file') or ''), '合同插件')
    except StudioError as exc:
        return False, str(exc)
    if not plugin_path.is_file():
        return False, f'合同插件文件不存在：{entry.get("file")}'
    try:
        from bcm_plugin_sdk import runner
        module = runner.load_plugin_local(plugin_path)
        result = runner.run_contract_case(module, case)
    except Exception as exc:  # noqa: BLE001
        return False, f'试跑失败：{type(exc).__name__}: {exc}'
    lines = [
        f'插件文件：{entry.get("file")}',
        f'合同类型：{getattr(module, "CONTRACT_NAME", "")}，key={contract_key}',
        f'用例：{result.get("caseName", "")}',
        '试跑方式：执行插件代码 check/apply 并模拟落账，不写入数据库',
        '',
        '\n'.join(runner.format_result(result)),
    ]
    failed = bool(result.get('errors') or
                  (result.get('precheck') or {}).get('problems'))
    return not failed, '\n'.join(lines)


def test_package(path: str | Path, *, strict: bool = False) -> tuple[bool, str]:
    """按 tests/cases.json 运行整包试跑，返回 (通过, 详细输出)。"""
    root = _root(path)
    if not (root / TEST_FILE).is_file():
        return False, f'还没有保存的测试文件：{TEST_FILE}'
    out = io.StringIO()
    code = 1
    with redirect_stdout(out), redirect_stderr(out):
        code = package_tools.cmd_test(argparse.Namespace(
            path=str(root), case=str(root / TEST_FILE), strict=strict))
    return code == 0, out.getvalue()


def build(path: str | Path, destination: str | Path) -> str:
    root = _root(path)
    for item in root.rglob('*'):
        if item.is_symlink():
            raise StudioError(f'比赛包目录里有符号链接，禁止打包：{item}')
    dest = Path(destination).expanduser().resolve()
    if dest.exists() and dest.is_dir():
        dest = dest / 'package.zip'
    tmp = tempfile.mkdtemp(prefix='bcm_studio_')
    out = Path(tmp) / 'package.zip'
    log = io.StringIO()
    try:
        with redirect_stdout(log), redirect_stderr(log):
            code = package_tools.cmd_build(
                argparse.Namespace(directory=str(root), out=str(out)))
        if code != 0 or not out.exists():
            raise StudioError(log.getvalue().strip() or '校验未通过，未打包')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out, dest)
        return str(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

INDUSTRY_HEADERS = ['industryKey', 'name', 'pluginFile', 'description']
FIELD_HEADERS = ['industryKey', 'fieldKey', 'name', 'type', 'defaultValue',
                 'formula', 'table', 'isCalculated', 'timerEnabled', 'timerTrigger']


def _scan_plugin_files(root: Path) -> list[dict]:
    """扫描 plugins/*.py，解析出 kind/key/name 与常量。"""
    found: list[dict] = []
    folder = root / 'plugins'
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob('*.py')):
        try:
            target = package_path(root, _rel(root, path), '插件')
            constants = _plugin_constants(target.read_text(encoding='utf-8'))
        except (OSError, StudioError):
            continue
        if not constants:
            continue
        if 'INDUSTRY_KEY' in constants:
            kind, key, name = 'INDUSTRY', constants.get('INDUSTRY_KEY'), constants.get('INDUSTRY_NAME')
        elif 'CONTRACT_KEY' in constants:
            kind, key, name = 'CONTRACT', constants.get('CONTRACT_KEY'), constants.get('CONTRACT_NAME')
        else:
            continue
        key = str(key or '').strip()
        if not key:
            continue
        found.append({
            'kind': kind, 'key': key, 'name': str(name or key),
            'path': path, 'constants': constants,
        })
    return found


def sync_plugins(path: str | Path) -> list[str]:
    """把 plugins/*.py 与 manifest 对齐：补登记、改 key/name、按 key 重命名、清理失效登记。"""
    root = _root(path)
    log: list[str] = []
    if not (root / 'manifest.yaml').exists():
        return log
    manifest = _read_manifest(root)
    existing = {str(entry.get('file')): dict(entry) for entry in manifest.get('plugins') or []}
    scanned = _scan_plugin_files(root)
    seen_keys: dict[str, str] = {}
    result: list[dict] = []
    for item in scanned:
        key = item['key']
        if key in seen_keys:
            log.append(f'跳过重复 key {key}：{item["path"].name} 与 {seen_keys[key]}')
            continue
        seen_keys[key] = item['path'].name
        prefix = 'contract' if item['kind'] == 'CONTRACT' else 'industry'
        target_name = f'{prefix}_{key}.py'
        target = item['path'].parent / target_name
        current = item['path']
        previous = existing.get(_rel(root, current)) or {}
        renamed_from_key = (
            previous
            and Path(str(previous.get('file'))).name
            == f'{prefix}_{previous.get("key")}.py'
            and str(previous.get('key')) != key
        )
        if renamed_from_key and current.name != target_name and not target.exists():
            current.rename(target)
            log.append(f'重命名 {current.name} → {target_name}（key 变更）')
            current = target
        rel = _rel(root, current)
        entry = {
            'file': rel,
            'kind': item['kind'],
            'key': key,
            'name': item['name'],
            'version': str(previous.get('version') or '1.0.0'),
            'sha256': _sha(current),
        }
        if previous:
            if str(previous.get('key')) != key:
                log.append(f'{rel}：manifest key {previous.get("key")} → {key}')
            if str(previous.get('name')) != item['name']:
                log.append(f'{rel}：manifest 名称 → {item["name"]}')
            if str(previous.get('sha256')) != entry['sha256']:
                log.append(f'{rel}：更新 sha256')
        else:
            log.append(f'登记新插件 {rel}（{item["kind"]} {key}）')
        result.append(entry)
    for rel in existing:
        try:
            full = package_path(root, rel, '插件')
        except StudioError:
            log.append(f'移除越界登记 {rel}')
            continue
        if not full.exists():
            log.append(f'移除失效登记 {rel}（文件不存在）')
        elif rel not in {item['file'] for item in result}:
            log.append(f'移除清单外登记 {rel}')
    manifest['plugins'] = result
    _write_manifest(root, manifest)
    return log


def _rel(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root)).replace('\\', '/')
    except ValueError:
        return str(path).replace('\\', '/')


def sync_industries_sheet(path: str | Path) -> list[str]:
    """按 INDUSTRY 插件重写 industries.xlsx 的 industries / fields 两张表。"""
    from openpyxl import Workbook, load_workbook

    root = _root(path)
    log: list[str] = []
    plugins = [item for item in _scan_plugin_files(root) if item['kind'] == 'INDUSTRY']
    target = root / 'sheets' / 'industries.xlsx'
    target.parent.mkdir(parents=True, exist_ok=True)
    workbook = load_workbook(target) if target.exists() else Workbook()
    if not target.exists():
        workbook.remove(workbook.active)
    descriptions: dict[str, str] = {}
    if 'industries' in workbook.sheetnames:
        sheet = workbook['industries']
        headers = [('' if cell.value is None else str(cell.value).strip())
                   for cell in next(sheet.iter_rows(min_row=1, max_row=1), [])]
        if 'industryKey' in headers and 'description' in headers:
            key_idx = headers.index('industryKey')
            desc_idx = headers.index('description')
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if key_idx < len(row) and row[key_idx]:
                    descriptions[str(row[key_idx])] = str(row[desc_idx] or '') if desc_idx < len(row) else ''
    # industries 表
    if 'industries' in workbook.sheetnames:
        del workbook['industries']
    industries = workbook.create_sheet('industries', 0)
    industries.append(list(INDUSTRY_HEADERS))
    for item in plugins:
        industries.append([item['key'], item['name'], f'plugins/{item["path"].name}',
                           descriptions.get(item['key'], '')])
    log.append(f'industries 表：{len(plugins)} 个产业')
    # fields 表（对账用，直接取插件 FIELDS）
    if 'fields' in workbook.sheetnames:
        del workbook['fields']
    fields_sheet = workbook.create_sheet('fields', 1)
    fields_sheet.append(list(FIELD_HEADERS))
    count = 0
    for item in plugins:
        for field in item['constants'].get('FIELDS') or []:
            if not isinstance(field, dict) or not field.get('key'):
                continue
            formula = str(field.get('formula') or '')
            fields_sheet.append([
                item['key'], str(field.get('key')), str(field.get('name') or ''),
                str(field.get('type') or 'NUMBER'),
                '' if field.get('default') is None else field.get('default'),
                formula,
                str(field.get('table') or 'entity'),
                'true' if formula else '',
                'true' if field.get('timerEnabled') else '',
                str(field.get('timerTrigger') or ''),
            ])
            count += 1
    log.append(f'fields 表：{count} 个字段（按插件 FIELDS 重建）')
    workbook.save(target)
    _update_manifest_file_sha(root, 'sheets/industries.xlsx')
    return log


def _update_manifest_file_sha(root: Path, rel: str) -> None:
    manifest_path = root / 'manifest.yaml'
    if not manifest_path.exists():
        return
    manifest = _read_manifest(root)
    changed = False
    for entry in manifest.get('sheets') or []:
        if str(entry.get('file')) == rel:
            entry['sha256'] = _sha(root / rel)
            changed = True
    if changed:
        _write_manifest(root, manifest)


def sync_workspace(path: str | Path) -> list[str]:
    """插件/清单/表格一次性对齐：manifest 登记 + industries.xlsx 两张表。"""
    root = _root(path)
    log = sync_plugins(root)
    log.extend(sync_industries_sheet(root))
    return log
SETTINGS_DIR = Path(os.environ.get('APPDATA') or Path.home()) / 'BCMPackageStudio'
SETTINGS_FILE = SETTINGS_DIR / 'settings.json'


def load_settings() -> dict:
    """读取工坊自己的设置（最近打开的比赛包等）。"""
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(**updates) -> dict:
    data = load_settings()
    data.update(updates)
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding='utf-8')
    except OSError:
        pass
    return data


def last_workspace() -> str:
    """上次打开、且仍然是合法比赛包（有 manifest.yaml）的目录；否则返回空。"""
    path = str(load_settings().get('lastWorkspace') or '').strip()
    if not path:
        return ''
    target = Path(path)
    return str(target) if (target / 'manifest.yaml').is_file() else ''


def recent_workspaces() -> list[str]:
    items = load_settings().get('recentWorkspaces') or []
    return [str(item) for item in items if str(item)]


def remember_workspace(path: str | Path) -> None:
    """记住这次打开的比赛包（下次启动自动打开），并维护最近列表。"""
    try:
        target = str(Path(path).resolve())
    except OSError:
        target = str(path)
    recent = [target] + [item for item in recent_workspaces() if item != target]
    save_settings(lastWorkspace=target, recentWorkspaces=recent[:6])
VERSION_RE = re.compile(r'^\d+(\.\d+){0,2}$')


def set_plugin_version(path: str | Path, file: str, version: str) -> None:
    """改 manifest 里单个插件的 version（重导入时作为新版本注册）。"""
    root = _root(path)
    version = (version or '').strip()
    if not VERSION_RE.match(version):
        raise StudioError('版本号格式应为 1、1.0 或 1.0.0')
    manifest = _read_manifest(root)
    for entry in manifest.get('plugins') or []:
        if str(entry.get('file')) == str(file):
            entry['version'] = version
            _write_manifest(root, manifest)
            return
    raise StudioError(f'manifest 里没有这个插件：{file}')



def _strip_contracts_sheet(root: Path) -> None:
    """工坊新建的包不含 contracts.xlsx（合同实例由系统在比赛期产生）。"""
    target = root / 'sheets' / 'contracts.xlsx'
    if target.exists():
        try:
            target.unlink()
        except OSError:
            return
    manifest_path = root / 'manifest.yaml'
    if not manifest_path.exists():
        return
    manifest = _read_manifest(root)
    sheets = [entry for entry in manifest.get('sheets') or []
              if str(entry.get('file')) != 'sheets/contracts.xlsx']
    if sheets != (manifest.get('sheets') or []):
        manifest['sheets'] = sheets
        _write_manifest(root, manifest)
