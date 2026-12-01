"""整站数据迁移：源服务器全量导出 / 目标服务器导入。

一个备份包包含：

    manifest.json          格式版本、数据库清单、media 统计、dump sha256
    db/global.dump         全局库（pg_dump custom 格式）
    db/comp_<id>.dump      每个比赛库
    media/...              media 上传文件（可选）
    RESTORE.md             导入步骤

运行命令（见 apps/global_/packages/management/commands/）：
    manage.py export_data --out backup/bcm-data.zip
    manage.py import_data --in backup/bcm-data.zip --yes

pg_dump/pg_restore 必须直连 PostgreSQL（PgBouncer transaction pooling 不支持），
端口为 6432 时会自动回退到 5432，可用 --pg-port 覆盖。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

FORMAT_VERSION = 1
DB_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,62}$')
DUMP_PREFIX = 'db/'
MEDIA_PREFIX = 'media/'


class TransferError(Exception):
    """数据迁移失败（命令层转成 CommandError）。"""


@dataclass(frozen=True)
class PgEndpoint:
    host: str
    port: str
    user: str
    password: str = ''

    def label(self) -> str:
        return f'{self.user}@{self.host}:{self.port}'

    def psycopg2_kwargs(self, dbname: str) -> dict:
        return {
            'dbname': dbname,
            'user': self.user,
            'password': self.password,
            'host': self.host,
            'port': self.port,
            'connect_timeout': 10,
        }


def direct_endpoint(*, host: str | None = None, port: str | None = None,
                    user: str | None = None, password: str | None = None) -> PgEndpoint:
    """应用的数据库连接（自动避开 PgBouncer 6432）。"""
    cfg = settings.DATABASES['default']
    _host = host or os.getenv('DATABASES_DIRECT_HOST') or cfg.get('HOST') or 'localhost'
    _port = str(port or os.getenv('DATABASES_DIRECT_PORT') or cfg.get('PORT') or '5432')
    if _port == '6432' and not port and not os.getenv('DATABASES_DIRECT_PORT'):
        # 部署默认 PgBouncer 在 6432，pg_dump/pg_restore 需要直连后端 PostgreSQL
        _port = '5432'
    _user = user or os.getenv('DATABASES_DIRECT_USER') or cfg.get('USER') or 'postgres'
    _password = password if password is not None else (
        os.getenv('DATABASES_DIRECT_PASSWORD') or cfg.get('PASSWORD') or '')
    return PgEndpoint(host=str(_host), port=str(_port), user=str(_user),
                      password=str(_password))


def admin_endpoint(base: PgEndpoint, *, host: str | None = None, port: str | None = None,
                   user: str | None = None, password: str | None = None) -> PgEndpoint:
    return PgEndpoint(
        host=str(host or base.host),
        port=str(port or base.port),
        user=str(user or base.user),
        password=str(password if password is not None else base.password),
    )


def pg_env(endpoint: PgEndpoint) -> dict:
    env = dict(os.environ)
    if endpoint.password:
        env['PGPASSWORD'] = endpoint.password
    else:
        env.pop('PGPASSWORD', None)
    env.setdefault('PGCONNECT_TIMEOUT', '10')
    return env


def find_pg_tool(name: str, explicit: str | None = None) -> str:
    """查找 pg_dump/pg_restore：显式路径 → PATH → Windows/Linux 安装目录。"""
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise TransferError(f'指定的 {name} 不存在：{path}')
        return str(path)
    found = shutil.which(name)
    if found:
        return found
    candidates: list[Path] = []
    if os.name == 'nt':
        base = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'PostgreSQL'
        if base.is_dir():
            candidates = sorted(base.glob(f'*/bin/{name}.exe'), reverse=True)
    else:
        candidates = sorted(Path('/usr/lib/postgresql').glob(f'*/bin/{name}'), reverse=True)
    for path in candidates:
        if path.is_file():
            return str(path)
    raise TransferError(
        f'找不到 {name}。请安装 PostgreSQL 客户端（Debian: apt install postgresql-client），'
        f'或通过 --{name.replace("_", "-")}=/path/to/{name} 指定路径。')


def tool_version(tool: str) -> str:
    try:
        result = subprocess.run([tool, '--version'], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TransferError(f'无法运行 {tool}：{exc}') from exc
    if result.returncode != 0:
        raise TransferError(f'{tool} --version 失败：{(result.stderr or "").strip()}')
    return (result.stdout or '').strip()


def _run_pg(cmd: list[str], endpoint: PgEndpoint, label: str) -> None:
    env = pg_env(endpoint)
    try:
        result = subprocess.run(cmd, env=env, capture_output=True, text=True,
                                encoding='utf-8', errors='replace')
    except OSError as exc:
        raise TransferError(f'{label} 启动失败：{exc}') from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip()
        raise TransferError(f'{label} 失败（exit {result.returncode}）：{detail[-4000:]}')


def dump_database(endpoint: PgEndpoint, dbname: str, target: Path, pg_dump: str) -> None:
    _check_dbname(dbname)
    cmd = [
        pg_dump, '--format=custom', '--no-owner', '--no-privileges',
        '--compress=6', '--file', str(target),
        '--host', endpoint.host, '--port', endpoint.port,
        '--username', endpoint.user, '--dbname', dbname,
    ]
    _run_pg(cmd, endpoint, f'导出数据库 {dbname}')


def restore_database(endpoint: PgEndpoint, dbname: str, source: Path, pg_restore: str) -> None:
    _check_dbname(dbname)
    cmd = [
        pg_restore, '--dbname', dbname,
        '--host', endpoint.host, '--port', endpoint.port, '--username', endpoint.user,
        '--clean', '--if-exists', '--no-owner', '--no-privileges',
        '--single-transaction', '--exit-on-error', str(source),
    ]
    _run_pg(cmd, endpoint, f'恢复数据库 {dbname}')


def _check_dbname(name: str) -> None:
    if not DB_NAME_RE.match(name or ''):
        raise TransferError(f'非法数据库名：{name!r}')


def _connect(endpoint: PgEndpoint, dbname: str):
    try:
        import psycopg2
    except ImportError as exc:  # pragma: no cover —— 项目依赖已包含
        raise TransferError('缺少 psycopg2，无法连接 PostgreSQL') from exc
    try:
        return psycopg2.connect(**endpoint.psycopg2_kwargs(dbname))
    except Exception as exc:  # noqa: BLE001
        raise TransferError(
            f'连接 PostgreSQL 失败（{endpoint.label()}/{dbname}）：{exc}') from exc


def database_exists(endpoint: PgEndpoint, dbname: str) -> bool:
    conn = _connect(endpoint, 'postgres')
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', [dbname])
            return cur.fetchone() is not None
    finally:
        conn.close()


def database_owner(endpoint: PgEndpoint, dbname: str) -> str:
    conn = _connect(endpoint, 'postgres')
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s', [dbname])
            row = cur.fetchone()
            return row[0] if row else ''
    finally:
        conn.close()


def create_database(endpoint: PgEndpoint, dbname: str, *, owner: str) -> None:
    """在 maintenance 库创建数据库；owner 必须是应用数据库用户，否则恢复后应用无权限。"""
    _check_dbname(dbname)
    from psycopg2 import sql as psql

    conn = _connect(endpoint, 'postgres')
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                psql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'UTF8'")
                .format(psql.Identifier(dbname), psql.Identifier(owner))
            )
    except Exception as exc:  # noqa: BLE001
        raise TransferError(
            f'创建数据库 {dbname} 失败：{exc}\n'
            '目标连接用户需要 CREATEDB 权限；可改用 PostgreSQL 管理员连接：'
            '--admin-user postgres --admin-password ...，或先手动 createdb。') from exc
    finally:
        conn.close()


def ensure_database(endpoint: PgEndpoint, dbname: str, *, owner: str,
                    admin: PgEndpoint | None = None) -> bool:
    """确保数据库存在，返回是否新建。"""
    if database_exists(admin or endpoint, dbname):
        return False
    create_database(admin or endpoint, dbname, owner=owner)
    return True


def database_table_count(endpoint: PgEndpoint, dbname: str) -> int:
    if not database_exists(endpoint, dbname):
        return 0
    conn = _connect(endpoint, dbname)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def active_connection_count(endpoint: PgEndpoint, dbname: str) -> int:
    """该库上的活动/事务中连接数（排除本检查连接）。空闲连接不影响 pg_restore。"""
    conn = _connect(endpoint, 'postgres')
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT count(*) FROM pg_stat_activity '
                'WHERE datname = %s AND pid <> pg_backend_pid() '
                "AND state IN ('active', 'idle in transaction', 'idle in transaction (aborted)')",
                [dbname])
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def competition_count(endpoint: PgEndpoint, dbname: str | None = None) -> int:
    """全局库里的比赛数（表不存在视为全新库）。"""
    target = dbname or settings.DATABASES['default']['NAME']
    conn = _connect(endpoint, target)
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT count(*) FROM competitions_competition')
            return int(cur.fetchone()[0])
    except Exception:  # noqa: BLE001 —— 表不存在/空库都按 0 处理
        conn.rollback()
        return 0
    finally:
        conn.close()


def competition_db_names(endpoint: PgEndpoint, dbname: str) -> set[str]:
    """全局库中所有非空比赛库名（用于导入后核对 manifest）。"""
    conn = _connect(endpoint, dbname)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT db_name FROM competitions_competition "
                "WHERE db_name IS NOT NULL AND db_name <> ''")
            return {str(row[0]) for row in cur.fetchall()}
    except Exception:  # noqa: BLE001 —— 表不存在/旧库返回空集合
        conn.rollback()
        return set()
    finally:
        conn.close()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def iter_media_files(root: Path):
    """遍历 media 文件（跳过符号链接）。"""
    root = Path(root)
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            yield path


def media_stats(root: Path) -> tuple[int, int]:
    count = size = 0
    for path in iter_media_files(root):
        count += 1
        size += path.stat().st_size
    return count, size


def safe_zip_member(name: str, *, prefix: str) -> str:
    """校验 zip 内成员路径，返回去掉前缀的 POSIX 相对路径。"""
    raw = str(name).replace('\\', '/')
    if raw.startswith('/') or '..' in raw.split('/'):
        raise TransferError(f'备份包包含非法路径：{name!r}')
    if not raw.startswith(prefix):
        raise TransferError(f'备份包路径不在 {prefix} 下：{name!r}')
    rel = raw[len(prefix):].strip('/')
    if not rel:
        raise TransferError(f'备份包包含空路径：{name!r}')
    return rel


def build_restore_notes(manifest: dict) -> str:
    return (
        '# BCM 数据迁移包\n\n'
        f'- 导出时间：{manifest.get("created_at")}\n'
        f'- 源全局库：{manifest.get("source_global_db")}\n'
        f'- 比赛库：{len(manifest.get("competitions") or [])} 个\n\n'
        '目标服务器（全新空库）执行：\n\n'
        '```bash\n'
        'cd /opt/bcm\n'
        'sudo systemctl stop bcm\n'
        '.venv/bin/python BusinessCompetitionManagerWeb/manage.py import_data \\\n'
        '    --in /path/to/bcm-data.zip --yes \\\n'
        '    --admin-user postgres --admin-password <管理员密码>\n'
        'sudo systemctl start bcm\n'
        '```\n\n'
        '注意：\n'
        '- 目标服务器先部署同版本代码并确认数据库可用；\n'
        '  import_data 会用 pg_restore --clean 覆盖目标库。\n'
        '- PgBouncer 部署时 pg_dump/pg_restore 需要直连 5432；\n'
        '  命令默认会从 6432 回退到 5432，可加 --pg-port 覆盖。\n'
        '- 备份包含用户密码哈希、日志与上传文件，请按敏感文件保管。\n'
    )


def write_zip(out: Path, files: list[tuple[Path, str]], *, manifest: dict,
              extra: dict[str, str] | None = None) -> None:
    """把文件写入 zip：files = [(本地路径, zip 内路径)]。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_suffix(out.suffix + '.part')
    try:
        with zipfile.ZipFile(partial, 'w', compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6) as archive:
            archive.writestr('manifest.json',
                             json.dumps(manifest, ensure_ascii=False, indent=2))
            for local, arc in files:
                archive.write(local, arc)
            for name, text in (extra or {}).items():
                archive.writestr(name, text)
        partial.replace(out)
    finally:
        if partial.exists():
            partial.unlink(missing_ok=True)


def read_manifest(archive: zipfile.ZipFile) -> dict:
    try:
        raw = archive.read('manifest.json')
    except KeyError as exc:
        raise TransferError('不是有效的 BCM 迁移包：缺少 manifest.json') from exc
    try:
        manifest = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TransferError(f'manifest.json 解析失败：{exc}') from exc
    if manifest.get('format_version') != FORMAT_VERSION:
        raise TransferError(
            f'不支持的备份格式版本：{manifest.get("format_version")!r}'
            f'（当前支持 {FORMAT_VERSION}）')
    return manifest


def hashes_match(archive: zipfile.ZipFile, dump_entries: list[dict]) -> list[str]:
    """流式校验备份包内 dump 的 sha256（空列表 = 全部通过）。"""
    problems: list[str] = []
    for entry in dump_entries:
        name = entry.get('dump') or ''
        expected = entry.get('sha256') or ''
        try:
            with archive.open(name) as handle:
                digest = hashlib.sha256()
                for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                    digest.update(chunk)
        except KeyError:
            problems.append(f'{name} 不存在')
            continue
        if expected and digest.hexdigest() != expected:
            problems.append(f'{name} 校验失败')
    return problems
