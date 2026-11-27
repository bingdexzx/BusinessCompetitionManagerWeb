"""比赛包制作工具：本地 FastAPI 服务（独立于 BCM 主系统）。

启动：
    python tools/package-studio/server.py
默认 http://127.0.0.1:8765

只读写本机选中的比赛包目录，不连接 BCM 数据库，也不修改主系统。
"""

from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / 'tools'
for extra in (str(TOOLS / 'package-tools'), str(TOOLS / 'plugin-sdk')):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import package_tools  # noqa: E402

DIST = Path(__file__).parent / 'web' / 'dist'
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

app = FastAPI(title='BCM 比赛包工坊', version='0.1.0')


@app.exception_handler(OSError)
async def _file_error(_request, exc: OSError):
    return JSONResponse(
        {'detail': f'文件操作失败：{exc}。请检查目录是否可写/被占用，或换一个目录。'},
        status_code=400,
    )
app.add_middleware(
    CORSMiddleware,
    allow_origins=['http://localhost:5173', 'http://127.0.0.1:5173'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)


class PathBody(BaseModel):
    path: str


class ManifestBody(BaseModel):
    path: str
    manifest: dict[str, Any]


class FileBody(BaseModel):
    path: str
    file: str
    content: str


class SheetBody(BaseModel):
    path: str
    file: str
    sheet: str
    headers: list[Any]
    rows: list[list[Any]]


class PluginBody(BaseModel):
    path: str
    kind: str
    key: str
    name: str
    content: str = ''


class PluginDeleteBody(BaseModel):
    path: str
    file: str


class DialogBody(BaseModel):
    initial: str = ''
    title: str = ''
    default_name: str = ''


class ImportPathBody(BaseModel):
    target: str
    zip_path: str


class BuildToBody(BaseModel):
    path: str
    destination: str


_DIALOG_LOCK = threading.Lock()


def _ask_directory(initial: str, title: str) -> str:
    import tkinter as tk
    from tkinter import filedialog

    if not _DIALOG_LOCK.acquire(blocking=False):
        raise HTTPException(409, '已有一个文件选择窗口打开，请先完成它')
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        kwargs = {'parent': root, 'title': title or '选择比赛包目录', 'mustexist': True}
        if initial:
            kwargs['initialdir'] = initial
        return filedialog.askdirectory(**kwargs)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(501, f'无法打开系统目录选择框：{exc}')
    finally:
        if root is not None:
            root.destroy()
        _DIALOG_LOCK.release()


def _ask_open_file(initial: str, title: str) -> str:
    import tkinter as tk
    from tkinter import filedialog

    if not _DIALOG_LOCK.acquire(blocking=False):
        raise HTTPException(409, '已有一个文件选择窗口打开，请先完成它')
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        kwargs = {
            'parent': root, 'title': title or '选择文件',
            'filetypes': [('比赛包 zip', '*.zip'), ('所有文件', '*.*')],
        }
        if initial:
            kwargs['initialdir'] = initial
        return filedialog.askopenfilename(**kwargs)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(501, f'无法打开系统文件选择框：{exc}')
    finally:
        if root is not None:
            root.destroy()
        _DIALOG_LOCK.release()


def _ask_save_file(initial: str, default_name: str, title: str) -> str:
    import tkinter as tk
    from tkinter import filedialog

    if not _DIALOG_LOCK.acquire(blocking=False):
        raise HTTPException(409, '已有一个文件选择窗口打开，请先完成它')
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        kwargs = {
            'parent': root, 'title': title or '保存比赛包',
            'initialfile': default_name or 'package.zip',
            'defaultextension': '.zip',
            'filetypes': [('比赛包 zip', '*.zip')],
        }
        if initial:
            kwargs['initialdir'] = initial
        return filedialog.asksaveasfilename(**kwargs)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(501, f'无法打开系统保存框：{exc}')
    finally:
        if root is not None:
            root.destroy()
        _DIALOG_LOCK.release()


def _root(value: str) -> Path:
    if not value or not value.strip():
        raise HTTPException(400, '请先选择比赛包目录')
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = REPO / path
    return path.resolve()


def _safe_rel(root: Path, relative: str) -> Path:
    if not relative or Path(relative).is_absolute():
        raise HTTPException(400, f'非法文件路径：{relative}')
    target = (root / relative).resolve()
    if target != root and root not in target.parents:
        raise HTTPException(400, f'文件路径越界：{relative}')
    return target


def _read_manifest(root: Path) -> dict:
    path = root / 'manifest.yaml'
    if not path.exists():
        raise HTTPException(404, '目录里没有 manifest.yaml，请先创建比赛包或导入 zip')
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f'manifest.yaml 解析失败：{exc}')
    if not isinstance(data, dict):
        raise HTTPException(400, 'manifest.yaml 顶层必须是对象')
    return data


def _write_manifest(root: Path, manifest: dict) -> None:
    import yaml

    (root / 'manifest.yaml').write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')


def _manifest_plugins(manifest: dict) -> list[dict]:
    rows = manifest.get('plugins')
    return rows if isinstance(rows, list) else []


def _sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _summary(root: Path) -> dict:
    manifest = _read_manifest(root)
    plugins = []
    for entry in _manifest_plugins(manifest):
        rel = str(entry.get('file') or '')
        path = root / rel if rel else None
        plugins.append({
            **entry,
            'exists': bool(path and path.exists()),
            'actualSha256': _sha(path) if path and path.exists() else '',
        })
    sheet_files = sorted(
        str(p.relative_to(root)).replace('\\', '/') for p in (root / 'sheets').glob('*.xlsx')
    ) if (root / 'sheets').is_dir() else []
    return {
        'path': str(root),
        'manifest': manifest,
        'plugins': plugins,
        'sheetFiles': sheet_files,
        'hasDashboard': (root / str(manifest.get('dashboard') or 'dashboard.json')).exists(),
        'hasRegionFields': (root / str(manifest.get('regionFields') or 'region-fields.json')).exists(),
    }


@app.post('/api/dialog/directory')
def dialog_directory(body: DialogBody):
    return {'path': _ask_directory(body.initial, body.title)}


@app.post('/api/dialog/open')
def dialog_open(body: DialogBody):
    return {'path': _ask_open_file(body.initial, body.title)}


@app.post('/api/dialog/save')
def dialog_save(body: DialogBody):
    return {'path': _ask_save_file(body.initial, body.default_name, body.title)}


@app.get('/api/health')
def health():
    return {'ok': True, 'service': 'package-studio'}


@app.post('/api/workspace/create')
def create_workspace(body: PathBody):
    root = _root(body.path)
    try:
        if root.exists() and not root.is_dir():
            raise HTTPException(400, f'路径不是目录：{root}')
        if root.exists() and any(root.iterdir()):
            raise HTTPException(400, f'目录非空，拒绝覆盖：{root}')
        root.mkdir(parents=True, exist_ok=True)
        probe = root / '.bcm_studio_write_test'
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = package_tools.cmd_init(argparse.Namespace(directory=str(root)))
        if code != 0:
            raise HTTPException(400, out.getvalue().strip() or '创建失败')
        return _summary(root)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(
            400,
            f'目录不可写或无法创建：{root}（{exc}）。请换一个目录，'
            '或检查 Windows 受控文件夹访问/只读属性。',
        )


@app.post('/api/workspace/open')
def open_workspace(body: PathBody):
    root = _root(body.path)
    if not root.is_dir():
        raise HTTPException(404, f'目录不存在：{root}')
    return _summary(root)


@app.post('/api/workspace/import')
def import_workspace(target: str = Form(...), file: UploadFile = File(...)):
    root = _root(target)
    if root.exists() and any(root.iterdir()):
        raise HTTPException(400, f'目标目录非空，请换一个目录：{root}')
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / 'upload.zip'
        raw.write_bytes(file.file.read())
        if not zipfile.is_zipfile(raw):
            raise HTTPException(400, '上传文件不是合法 zip')
        extract = Path(tmp) / 'extract'
        extract.mkdir()
        with zipfile.ZipFile(raw) as archive:
            for member in archive.infolist():
                name = member.filename
                dest = (extract / name).resolve()
                if dest != extract and extract not in dest.parents:
                    raise HTTPException(400, f'压缩包含非法路径：{name}')
            archive.extractall(extract)
        if not (extract / 'manifest.yaml').exists():
            raise HTTPException(400, 'zip 根目录缺少 manifest.yaml')
        root.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(extract, root)
    return _summary(root)


@app.post('/api/workspace/import-path')
def import_workspace_path(body: ImportPathBody):
    target = _root(body.target)
    if target.exists() and any(target.iterdir()):
        raise HTTPException(400, f'目标目录非空，请换一个目录：{target}')
    zip_path = Path(body.zip_path).expanduser().resolve()
    if not zip_path.is_file() or not zipfile.is_zipfile(zip_path):
        raise HTTPException(400, f'不是合法 zip：{zip_path}')
    with tempfile.TemporaryDirectory() as tmp:
        extract = Path(tmp) / 'extract'
        extract.mkdir()
        with zipfile.ZipFile(zip_path) as archive:
            for member in archive.infolist():
                dest = (extract / member.filename).resolve()
                if dest != extract and extract not in dest.parents:
                    raise HTTPException(400, f'压缩包含非法路径：{member.filename}')
            archive.extractall(extract)
        if not (extract / 'manifest.yaml').exists():
            raise HTTPException(400, 'zip 根目录缺少 manifest.yaml')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(extract, target)
    return _summary(target)


@app.get('/api/workspace')
def workspace(path: str):
    return _summary(_root(path))


@app.get('/api/manifest')
def get_manifest(path: str):
    root = _root(path)
    return {'manifest': _read_manifest(root), 'summary': _summary(root)}


@app.put('/api/manifest')
def save_manifest(body: ManifestBody):
    root = _root(body.path)
    _write_manifest(root, body.manifest)
    return _summary(root)


@app.get('/api/plugins')
def list_plugins(path: str):
    root = _root(path)
    manifest = _read_manifest(root)
    entries = {str(e.get('file')): e for e in _manifest_plugins(manifest)}
    files = []
    for plugin in sorted((root / 'plugins').glob('*.py')) if (root / 'plugins').is_dir() else []:
        rel = str(plugin.relative_to(root)).replace('\\', '/')
        files.append({
            'file': rel,
            'content': plugin.read_text(encoding='utf-8'),
            'sha256': _sha(plugin),
            'manifest': entries.get(rel),
        })
    return {'plugins': files}


@app.get('/api/plugin/template')
def plugin_template(kind: str):
    name = 'contract_template.py' if kind.upper() == 'CONTRACT' else 'industry_template.py'
    path = TEMPLATES / name
    if not path.exists():
        raise HTTPException(404, f'模板不存在：{name}')
    return {'content': path.read_text(encoding='utf-8')}


class PluginFileBody(BaseModel):
    path: str
    file: str
    content: str


@app.put('/api/plugin/file')
def save_plugin_file(body: PluginFileBody):
    root = _root(body.path)
    target = _safe_rel(root, body.file)
    if target.suffix != '.py' or 'plugins' not in target.parts:
        raise HTTPException(400, '插件必须位于 plugins/ 目录下的 .py 文件')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding='utf-8')
    manifest = _read_manifest(root)
    for entry in _manifest_plugins(manifest):
        if str(entry.get('file')) == body.file:
            entry['sha256'] = _sha(target)
            break
    _write_manifest(root, manifest)
    return {'file': body.file, 'sha256': _sha(target)}


@app.post('/api/plugin')
def add_plugin(body: PluginBody):
    root = _root(body.path)
    kind = body.kind.upper()
    if kind not in ('CONTRACT', 'INDUSTRY'):
        raise HTTPException(400, 'kind 必须是 CONTRACT 或 INDUSTRY')
    key = body.key.strip()
    if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', key):
        raise HTTPException(400, 'key 只能包含字母/数字/下划线')
    prefix = 'contract' if kind == 'CONTRACT' else 'industry'
    rel = f'plugins/{prefix}_{key}.py'
    target = _safe_rel(root, rel)
    if target.exists():
        raise HTTPException(400, f'插件已存在：{rel}')
    template_name = 'contract_template.py' if kind == 'CONTRACT' else 'industry_template.py'
    content = (TEMPLATES / template_name).read_text(encoding='utf-8')
    content = re.sub(r"^(CONTRACT_KEY|INDUSTRY_KEY)\s*=\s*['\"].*['\"]$",
                     lambda m: f"{m.group(1)} = '{key}'", content, flags=re.M)
    content = re.sub(r"^(CONTRACT_NAME|INDUSTRY_NAME)\s*=\s*['\"].*['\"]$",
                     lambda m: f"{m.group(1)} = '{body.name.strip() or key}'",
                     content, flags=re.M)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')
    manifest = _read_manifest(root)
    manifest.setdefault('plugins', []).append({
        'file': rel, 'kind': kind, 'key': key,
        'name': body.name.strip() or key, 'version': '1.0.0',
        'sha256': _sha(target),
    })
    _write_manifest(root, manifest)
    return {'file': rel, 'content': content}


@app.delete('/api/plugin')
def delete_plugin(body: PluginDeleteBody):
    root = _root(body.path)
    target = _safe_rel(root, body.file)
    if 'plugins' not in target.parts or target.suffix != '.py':
        raise HTTPException(400, '只能删除 plugins/ 下的 .py')
    if target.exists():
        target.unlink()
    manifest = _read_manifest(root)
    manifest['plugins'] = [
        e for e in _manifest_plugins(manifest) if str(e.get('file')) != body.file
    ]
    _write_manifest(root, manifest)
    return {'ok': True}


@app.get('/api/file')
def read_file(path: str, file: str):
    root = _root(path)
    target = _safe_rel(root, file)
    if not target.exists():
        return {'file': file, 'content': '', 'exists': False}
    return {'file': file, 'content': target.read_text(encoding='utf-8'), 'exists': True}


@app.put('/api/file')
def write_file(body: FileBody):
    root = _root(body.path)
    target = _safe_rel(root, body.file)
    if target.suffix == '.json':
        try:
            json.loads(body.content or '{}')
        except ValueError as exc:
            raise HTTPException(400, f'JSON 不合法：{exc}')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding='utf-8')
    return {'ok': True, 'file': body.file}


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


def _read_workbook(path: Path) -> dict:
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


@app.get('/api/sheets')
def list_sheets(path: str):
    root = _root(path)
    files = []
    for file in sorted((root / 'sheets').glob('*.xlsx')) if (root / 'sheets').is_dir() else []:
        try:
            files.append({
                'file': f'sheets/{file.name}',
                'sheets': _read_workbook(file),
            })
        except Exception as exc:  # noqa: BLE001
            files.append({'file': f'sheets/{file.name}', 'error': str(exc), 'sheets': {}})
    return {'files': files, 'basedata': list(BASEDATA_TABLES),
            'basedataHeaders': BASEDATA_HEADERS}


@app.put('/api/sheet')
def save_sheet(body: SheetBody):
    from openpyxl import Workbook, load_workbook

    root = _root(body.path)
    target = _safe_rel(root, body.file)
    if target.suffix != '.xlsx':
        raise HTTPException(400, '只支持 .xlsx')
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        workbook = load_workbook(target)
    else:
        workbook = Workbook()
        workbook.remove(workbook.active)
    if body.sheet in workbook.sheetnames:
        del workbook[body.sheet]
    worksheet = workbook.create_sheet(body.sheet)
    worksheet.append(list(body.headers))
    for row in body.rows:
        worksheet.append(list(row))
    workbook.save(target)
    return {'ok': True, 'file': body.file, 'sheet': body.sheet}


@app.post('/api/validate')
def validate(body: PathBody):
    root = _root(body.path)
    out = io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(out):
            code = package_tools.check_directory(root)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f'校验执行失败：{exc}')
    text = out.getvalue()
    return {
        'ok': code == 0,
        'output': text,
        'errors': [line.strip(' ✗') for line in text.splitlines() if '✗' in line],
    }


@app.post('/api/build')
def build(body: PathBody):
    root = _root(body.path)
    tmp = tempfile.mkdtemp(prefix='bcm_studio_')
    out = Path(tmp) / 'package.zip'
    log = io.StringIO()
    try:
        with redirect_stdout(log), redirect_stderr(log):
            code = package_tools.cmd_build(argparse.Namespace(directory=str(root), out=str(out)))
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(500, f'打包执行失败：{exc}')
    if code != 0 or not out.exists():
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(400, log.getvalue().strip() or '校验未通过，未打包')
    name = _read_manifest(root).get('competition', {}).get('name') or root.name
    safe_name = re.sub(r'[\\/:*?"<>|]+', '_', str(name))[:80] or 'package'
    return FileResponse(
        out, media_type='application/zip', filename=f'{safe_name}.zip',
        background=BackgroundTask(shutil.rmtree, tmp, True),
    )


@app.post('/api/build-to')
def build_to(body: BuildToBody):
    root = _root(body.path)
    destination = Path(body.destination).expanduser()
    if not destination.is_absolute():
        destination = (REPO / destination).resolve()
    if destination.exists() and destination.is_dir():
        destination = destination / 'package.zip'
    tmp = tempfile.mkdtemp(prefix='bcm_studio_')
    out = Path(tmp) / 'package.zip'
    log = io.StringIO()
    try:
        with redirect_stdout(log), redirect_stderr(log):
            code = package_tools.cmd_build(
                argparse.Namespace(directory=str(root), out=str(out)))
        if code != 0 or not out.exists():
            raise HTTPException(400, log.getvalue().strip() or '校验未通过，未打包')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out, destination)
        return {'saved': str(destination)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if DIST.exists():
    assets = DIST / 'assets'
    if assets.exists():
        app.mount('/assets', StaticFiles(directory=assets), name='assets')


@app.get('/{full_path:path}')
def spa(full_path: str):
    if full_path.startswith('api/'):
        raise HTTPException(404, '接口不存在')
    index = DIST / 'index.html'
    if index.exists():
        return FileResponse(index)
    return JSONResponse(
        {'error': '前端尚未构建：请在 tools/package-studio/web 执行 npm install && npm run build'},
        status_code=503,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description='BCM 比赛包工坊（本地服务）')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--reload', action='store_true')
    args = parser.parse_args()
    try:
        import uvicorn
    except ImportError:
        raise SystemExit('缺少依赖：请在 tools/package-studio 下执行 uv sync 后重试')
    print(f'Package Studio: http://{args.host}:{args.port}')
    uvicorn.run(app, host=args.host, port=args.port, reload=args.reload)


if __name__ == '__main__':
    main()
