"""比赛包工坊核心：直接读写本地比赛包目录，不依赖 BCM 后端/数据库。"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / 'tools'
for extra in (str(TOOLS / 'package-tools'), str(TOOLS / 'plugin-sdk')):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import package_tools  # noqa: E402

TEMPLATES = TOOLS / 'plugin-sdk' / 'templates'
BASEDATA_TABLES = (
    'fuels', 'warehouses', 'vehicles', 'maps', 'materials',
    'products', 'parts', 'infrastructures', 'tech_tree', 'production_lines',
)
BASEDATA_HEADERS = {
    'fuels': ['code', 'name', 'unit', 'energyValue', 'price', 'notes'],
    'warehouses': ['code', 'name', 'capacity', 'regionCode', 'notes'],
    'vehicles': ['code', 'name', 'vehicleType', 'loadCapacity', 'speed',
                 'fuelCode', 'fuelConsumption', 'notes'],
    'maps': ['code', 'name', 'regionType', 'adjacentCodes', 'distance', 'notes'],
    'materials': ['code', 'name', 'unit', 'basePrice', 'notes'],
    'products': ['code', 'name', 'unit', 'basePrice', 'notes'],
    'parts': ['code', 'name', 'unit', 'basePrice', 'compatibleTypes', 'notes'],
    'infrastructures': ['code', 'name', 'infraType', 'buildCost',
                        'maintenanceCost', 'effect', 'notes'],
    'tech_tree': ['code', 'name', 'prerequisiteCodes', 'researchCost', 'effect', 'notes'],
    'production_lines': ['code', 'name', 'inputs', 'outputs', 'capacity',
                         'buildCost', 'notes'],
}


class StudioError(Exception):
    pass


def _root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (REPO / path).resolve()
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_manifest(root: Path) -> dict:
    path = root / 'manifest.yaml'
    if not path.exists():
        raise StudioError('目录里没有 manifest.yaml，请先创建比赛包或导入 zip')
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception as exc:  # noqa: BLE001
        raise StudioError(f'manifest.yaml 解析失败：{exc}')
    if not isinstance(data, dict):
        raise StudioError('manifest.yaml 顶层必须是对象')
    return data


def _write_manifest(root: Path, manifest: dict) -> None:
    import yaml

    (root / 'manifest.yaml').write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')


def summary(root: Path) -> dict:
    root = _root(root)
    manifest = _read_manifest(root)
    plugins = []
    for entry in manifest.get('plugins') or []:
        rel = str(entry.get('file') or '')
        path = root / rel if rel else None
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
        return summary(root)
    except StudioError:
        raise
    except OSError as exc:
        raise StudioError(
            f'目录不可写或无法创建：{root}（{exc}）。请以管理员运行，或换一个目录。')


def _extract_zip(zip_path: Path, target: Path) -> None:
    if target.exists() and any(target.iterdir()):
        raise StudioError(f'目标目录非空，请换一个目录：{target}')
    if not zip_path.is_file() or not zipfile.is_zipfile(zip_path):
        raise StudioError(f'不是合法 zip：{zip_path}')
    with tempfile.TemporaryDirectory() as tmp:
        extract = Path(tmp) / 'extract'
        extract.mkdir()
        with zipfile.ZipFile(zip_path) as archive:
            for member in archive.infolist():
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
    _write_manifest(root, manifest)
    return summary(root)


def list_plugins(path: str | Path) -> list[dict]:
    root = _root(path)
    manifest = _read_manifest(root)
    entries = {str(e.get('file')): e for e in manifest.get('plugins') or []}
    result = []
    folder = root / 'plugins'
    if folder.is_dir():
        for plugin in sorted(folder.glob('*.py')):
            rel = str(plugin.relative_to(root)).replace('\\', '/')
            result.append({
                'file': rel,
                'content': plugin.read_text(encoding='utf-8'),
                'sha256': _sha(plugin),
                'manifest': entries.get(rel),
            })
    return result


def add_plugin(path: str | Path, kind: str, key: str, name: str) -> str:
    root = _root(path)
    kind = kind.upper()
    if kind not in ('CONTRACT', 'INDUSTRY'):
        raise StudioError('kind 必须是 CONTRACT 或 INDUSTRY')
    key = key.strip()
    if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', key):
        raise StudioError('key 只能包含字母/数字/下划线')
    prefix = 'contract' if kind == 'CONTRACT' else 'industry'
    rel = f'plugins/{prefix}_{key}.py'
    target = root / rel
    if target.exists():
        raise StudioError(f'插件已存在：{rel}')
    template_name = 'contract_template.py' if kind == 'CONTRACT' else 'industry_template.py'
    content = (TEMPLATES / template_name).read_text(encoding='utf-8')
    content = re.sub(r"^(CONTRACT_KEY|INDUSTRY_KEY)\s*=\s*['\"].*['\"]$",
                     lambda m: f"{m.group(1)} = '{key}'", content, flags=re.M)
    content = re.sub(r"^(CONTRACT_NAME|INDUSTRY_NAME)\s*=\s*['\"].*['\"]$",
                     lambda m: f"{m.group(1)} = '{name.strip() or key}'", content, flags=re.M)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')
    manifest = _read_manifest(root)
    manifest.setdefault('plugins', []).append({
        'file': rel, 'kind': kind, 'key': key,
        'name': name.strip() or key, 'version': '1.0.0',
        'sha256': _sha(target),
    })
    _write_manifest(root, manifest)
    return rel


def save_plugin(path: str | Path, file: str, content: str) -> None:
    root = _root(path)
    target = (root / file).resolve()
    if root not in target.parents or target.suffix != '.py' or 'plugins' not in target.parts:
        raise StudioError('插件必须位于 plugins/ 目录下的 .py 文件')
    target.write_text(content, encoding='utf-8')
    manifest = _read_manifest(root)
    for entry in manifest.get('plugins') or []:
        if str(entry.get('file')) == file:
            entry['sha256'] = _sha(target)
            break
    _write_manifest(root, manifest)


def delete_plugin(path: str | Path, file: str) -> None:
    root = _root(path)
    target = (root / file).resolve()
    if root not in target.parents or target.suffix != '.py' or 'plugins' not in target.parts:
        raise StudioError('只能删除 plugins/ 下的 .py')
    target.unlink(missing_ok=True)
    manifest = _read_manifest(root)
    manifest['plugins'] = [
        e for e in manifest.get('plugins') or [] if str(e.get('file')) != file
    ]
    _write_manifest(root, manifest)


def read_text(path: str | Path, file: str) -> tuple[str, bool]:
    root = _root(path)
    target = (root / file).resolve()
    if root not in target.parents:
        raise StudioError(f'文件路径越界：{file}')
    if not target.exists():
        return '', False
    return target.read_text(encoding='utf-8'), True


def write_text(path: str | Path, file: str, content: str) -> None:
    root = _root(path)
    target = (root / file).resolve()
    if root not in target.parents:
        raise StudioError(f'文件路径越界：{file}')
    if target.suffix == '.json':
        try:
            json.loads(content or '{}')
        except ValueError as exc:
            raise StudioError(f'JSON 不合法：{exc}')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')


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


def list_sheets(path: str | Path) -> list[dict]:
    root = _root(path)
    files = []
    folder = root / 'sheets'
    if folder.is_dir():
        for file in sorted(folder.glob('*.xlsx')):
            try:
                files.append({
                    'file': f'sheets/{file.name}',
                    'sheets': read_workbook(file),
                })
            except Exception as exc:  # noqa: BLE001
                files.append({'file': f'sheets/{file.name}', 'error': str(exc), 'sheets': {}})
    return files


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
    if sheet in workbook.sheetnames:
        del workbook[sheet]
    worksheet = workbook.create_sheet(sheet)
    worksheet.append(list(headers))
    for row in rows:
        worksheet.append(list(row))
    workbook.save(target)


def repair_permissions(path: str | Path) -> str:
    """Windows：授予当前用户对比赛包目录的完全控制，并尝试放行受控文件夹访问。"""
    if os.name != 'nt':
        raise StudioError('只有 Windows 需要修复目录权限')
    target = _root(path)
    if not target.exists():
        target = target.parent
    if not target.exists():
        raise StudioError(f'目录不存在，无法修复：{target}')

    who = subprocess.run(
        ['whoami'], capture_output=True, text=True, check=False).stdout.strip()
    if not who:
        raise StudioError('无法确定当前 Windows 用户（whoami 失败）')

    logs: list[str] = []

    def run(command: list[str]) -> int:
        proc = subprocess.run(command, capture_output=True, text=True,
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

    python = sys.executable.replace("'", "''")
    cfa_script = (
        "$ErrorActionPreference='Stop';"
        "try { $p=Get-MpPreference;"
        "if ($p.EnableControlledFolderAccess -eq 1) {"
        f"Add-MpPreference -ControlledFolderAccessAllowedApplications '{python}';"
        "Write-Output 'CFA_ALLOWED' } else { Write-Output 'CFA_OFF' } }"
        "catch { Write-Output ('CFA_SKIP: ' + $_.Exception.Message) }"
    )
    run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
         '-Command', cfa_script])

    try:
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        return '\n'.join(logs) + '\n\n目录权限修复完成。'
    except OSError as exc:
        raise StudioError(
            '权限修复后仍不可写：' + str(exc) + '\n\n' + '\n'.join(logs))


def validate(path: str | Path) -> tuple[bool, str]:
    root = _root(path)
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        code = package_tools.check_directory(root)
    return code == 0, out.getvalue()


def build(path: str | Path, destination: str | Path) -> str:
    root = _root(path)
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
