"""整站数据导入：把 export_data 生成的 zip 恢复到全新空库 + media。"""

from __future__ import annotations

import shutil
import stat
import sys
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from apps.common.tempdirs import temporary_dir
from apps.competition.provisioning import register_competition_db
from apps.global_.packages import data_transfer as dt


class Command(BaseCommand):
    help = '导入 export_data 备份包到当前服务器（要求目标库全新/空）'

    def add_arguments(self, parser):
        parser.add_argument('--in', '-i', dest='input', required=True, help='备份 zip 路径')
        parser.add_argument('--yes', action='store_true', help='跳过确认（自动化部署必须加）')
        parser.add_argument('--no-media', action='store_true', help='不恢复 media 文件')
        parser.add_argument('--force', action='store_true',
                            help='目标已有数据时仍继续（会覆盖；仍要求活动连接为 0）')
        parser.add_argument('--no-migrate', action='store_true', help='恢复后不执行 migrate')
        parser.add_argument('--dry-run', action='store_true', help='只校验备份与目标，不改数据')
        parser.add_argument('--pg-host', help='PostgreSQL 直连主机')
        parser.add_argument('--pg-port', help='PostgreSQL 直连端口（默认自动避开 PgBouncer 6432）')
        parser.add_argument('--pg-user', help='PostgreSQL 用户')
        parser.add_argument('--pg-password', help='PostgreSQL 密码（建议用 PGPASSWORD）')
        parser.add_argument('--pg-restore', help='pg_restore 可执行文件路径')
        parser.add_argument('--admin-host', help='建库用管理员 PostgreSQL 主机（默认同目标）')
        parser.add_argument('--admin-port', help='建库用管理员 PostgreSQL 端口')
        parser.add_argument('--admin-user', help='建库用管理员用户（默认同目标用户）')
        parser.add_argument('--admin-password', help='建库用管理员密码')

    def handle(self, *args, **options):
        try:
            self._run(options)
        except dt.TransferError as exc:
            raise CommandError(str(exc)) from exc

    # ---------------------------------------------------------------- 主流程
    def _run(self, options) -> None:
        endpoint = dt.direct_endpoint(
            host=options.get('pg_host'), port=options.get('pg_port'),
            user=options.get('pg_user'), password=options.get('pg_password'))
        admin_ep = dt.admin_endpoint(
            endpoint,
            host=options.get('admin_host'), port=options.get('admin_port'),
            user=options.get('admin_user'), password=options.get('admin_password'))
        pg_restore = dt.find_pg_tool('pg_restore', options.get('pg_restore'))

        archive_path = Path(options['input']).expanduser()
        if not archive_path.is_file():
            raise dt.TransferError(f'备份文件不存在：{archive_path}')

        self.stdout.write(f'目标 PostgreSQL：{endpoint.label()}（{dt.tool_version(pg_restore)}）')
        global_db = settings.DATABASES['default']['NAME']
        dt._check_dbname(global_db)
        comps: list[dict] = []

        with zipfile.ZipFile(archive_path) as archive, \
                temporary_dir('bcm-import-') as tmp:
            manifest = dt.read_manifest(archive)
            self._print_manifest(manifest, global_db)
            dump_entries = self._dump_entries(manifest)
            problems = dt.hashes_match(archive, dump_entries)
            if problems:
                raise dt.TransferError('备份包校验失败：' + '；'.join(problems[:10]))
            self.stdout.write('备份包 sha256 校验通过')

            if options.get('dry_run'):
                self._check_target(endpoint, global_db, manifest, force=True,
                                   dry_run=True)
                self.stdout.write(self.style.SUCCESS('dry-run：备份包有效，未修改目标'))
                return

            self._check_target(endpoint, global_db, manifest, force=options['force'])
            self._check_media(manifest, force=options['force'],
                              no_media=options.get('no_media', False))
            self._confirm(options, manifest, global_db, archive_path)

            tmp_dir = Path(tmp)
            global_dump = self._extract(archive, manifest['global']['dump'], tmp_dir)
            comp_dumps: list[tuple[dict, Path]] = []
            for comp in manifest.get('competitions') or []:
                comp['db_name'] = str(comp.get('db_name') or '')
                comp_dumps.append((comp, self._extract(archive, comp['dump'], tmp_dir)))

            # 全局库
            created = dt.ensure_database(endpoint, global_db, owner=endpoint.user,
                                         admin=admin_ep)
            self._check_owner(endpoint, global_db)
            self.stdout.write(f'恢复全局库 {global_db}（{"新建" if created else "已存在"}）…')
            connections.close_all()
            dt.restore_database(endpoint, global_db, global_dump, pg_restore)

            restored_comps = dt.competition_count(endpoint, global_db)
            expected = (len(manifest.get('competitions') or [])
                        + len(manifest.get('skipped_competitions') or []))
            if restored_comps != expected:
                raise dt.TransferError(
                    f'全局库恢复后比赛数异常：{restored_comps} != 备份中的 {expected}')
            expected_names = {str(c['db_name']) for c in manifest.get('competitions') or []}
            actual_names = dt.competition_db_names(endpoint, global_db)
            if expected_names - actual_names:
                raise dt.TransferError(
                    '全局库恢复后比赛库名与 manifest 不一致：'
                    f'缺少 {sorted(expected_names - actual_names)[:10]}')

            # 比赛库
            for comp, dump_path in comp_dumps:
                db_name = comp['db_name']
                comps.append(comp)
                created = dt.ensure_database(endpoint, db_name, owner=endpoint.user,
                                             admin=admin_ep)
                self._check_owner(endpoint, db_name)
                self.stdout.write(f'恢复比赛库 {db_name}（{"新建" if created else "已存在"}）…')
                dt.restore_database(endpoint, db_name, dump_path, pg_restore)

            media_files = 0
            if manifest.get('media', {}).get('included') and not options.get('no_media'):
                media_files = self._restore_media(archive, manifest, options['force'])

        # 事务/连接已关：按目标代码版本补齐迁移（源包可能是旧版本 schema）
        if not options.get('no_migrate'):
            self.stdout.write('执行数据库迁移…')
            call_command('migrate', database='default', interactive=False, verbosity=1)
            for comp in comps:
                alias = register_competition_db(comp['db_name'])
                call_command('migrate', database=alias, interactive=False, verbosity=0)
            self.stdout.write('迁移完成')

        self.stdout.write(self.style.SUCCESS(
            f'导入完成：全局库 1 个、比赛库 {len(comps)} 个、media {media_files} 个文件'))
        self.stdout.write(
            '下一步：重启服务（systemctl restart bcm / run_servers.py），'
            '打开站点用旧管理员账号登录验证。')

    # ---------------------------------------------------------------- 工具
    def _print_manifest(self, manifest: dict, target_global: str) -> None:
        comps = manifest.get('competitions') or []
        media = manifest.get('media') or {}
        source_global = manifest.get('source_global_db') or ''
        self.stdout.write(
            f'备份包：{manifest.get("created_at")}，源全局库 {source_global}，'
            f'比赛库 {len(comps)} 个，media {media.get("files", 0)} 个文件')
        if source_global and source_global != target_global:
            self.stdout.write(self.style.WARNING(
                f'源全局库名 {source_global} ≠ 目标 {target_global}：'
                '只迁移数据，目标库名以当前 .env 为准'))
        source_version = manifest.get('app_version') or ''
        target_version = getattr(settings, 'APP_VERSION', '')
        if source_version and target_version and source_version != target_version:
            self.stdout.write(self.style.WARNING(
                f'源 APP_VERSION={source_version}，目标={target_version}：'
                '恢复后会自动 migrate；建议先用同版本导入，跨大版本请先备份目标库并测试'))
        skipped = manifest.get('skipped_competitions') or []
        if skipped:
            self.stdout.write(f'备份中跳过了 {len(skipped)} 个未建库的比赛')

    def _dump_entries(self, manifest: dict) -> list[dict]:
        entries = [manifest.get('global') or {}]
        entries.extend(manifest.get('competitions') or [])
        for entry in entries:
            name = str(entry.get('dump') or '')
            if not name.startswith('db/') or not name.endswith('.dump'):
                raise dt.TransferError(f'备份包数据库条目非法：{name!r}')
            comp = entry.get('db_name')
            if comp is not None:
                dt._check_dbname(str(comp))
                if not str(comp).startswith('comp_'):
                    raise dt.TransferError(f'比赛库名必须以 comp_ 开头：{comp!r}')
        return entries

    def _check_target(self, endpoint, global_db: str, manifest: dict, *,
                      force: bool, dry_run: bool = False) -> None:
        """检查目标是否全新、是否有活动连接。"""
        if dt.database_exists(endpoint, global_db):
            count = dt.competition_count(endpoint, global_db)
            if count and not force:
                raise dt.TransferError(
                    f'目标全局库 {global_db} 已有 {count} 场比赛，不是空库；'
                    '确认要覆盖请加 --force')
            if not dry_run:
                active = dt.active_connection_count(endpoint, global_db)
                if active:
                    raise dt.TransferError(
                        f'目标全局库还有 {active} 个活动连接，请先停止服务（systemctl stop bcm）再导入')
        for comp in manifest.get('competitions') or []:
            db_name = str(comp.get('db_name') or '')
            if not dt.database_exists(endpoint, db_name):
                continue
            tables = dt.database_table_count(endpoint, db_name)
            if tables and not force:
                raise dt.TransferError(
                    f'目标比赛库 {db_name} 已有 {tables} 张表，不是空库；'
                    '确认要覆盖请加 --force')
            if not dry_run:
                active = dt.active_connection_count(endpoint, db_name)
                if active:
                    raise dt.TransferError(
                        f'目标比赛库 {db_name} 还有 {active} 个活动连接，请先停止服务再导入')

    def _check_owner(self, endpoint, db_name: str) -> None:
        owner = dt.database_owner(endpoint, db_name)
        if owner and owner != endpoint.user:
            raise dt.TransferError(
                f'目标库 {db_name} 的 owner 是 {owner}，而连接用户是 {endpoint.user}；'
                'pg_restore 会因权限失败。请用管理员预先把库 owner 改成目标用户，'
                '或在部署脚本中用 createdb -O 建库。')

    def _check_media(self, manifest: dict, *, force: bool, no_media: bool) -> None:
        if no_media or not manifest.get('media', {}).get('included'):
            return
        media_root = Path(settings.MEDIA_ROOT)
        existing = list(dt.iter_media_files(media_root))
        if existing and not force:
            raise dt.TransferError(
                f'目标 media 目录已有 {len(existing)} 个文件：{media_root}；'
                '确认覆盖请加 --force（会先把原 media 改名备份）')

    def _confirm(self, options, manifest: dict, global_db: str, archive: Path) -> None:
        if options.get('yes'):
            return
        if not sys.stdin.isatty():
            raise dt.TransferError('非交互环境必须加 --yes 才能导入')
        comps = len(manifest.get('competitions') or [])
        answer = input(
            f'即将把 {archive.name} 恢复到 {global_db}（全局库 + {comps} 个比赛库，'
            '会覆盖目标数据），输入 yes 继续：')
        if answer.strip().lower() != 'yes':
            raise dt.TransferError('已取消导入')

    def _extract(self, archive: zipfile.ZipFile, member: str, tmp_dir: Path) -> Path:
        safe = dt.safe_zip_member(member, prefix='db/')
        target = tmp_dir / Path(safe).name
        with archive.open(member) as src, target.open('wb') as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        return target

    def _restore_media(self, archive: zipfile.ZipFile, manifest: dict,
                       force: bool) -> int:
        media_root = Path(settings.MEDIA_ROOT)
        existing = [p for p in dt.iter_media_files(media_root)]
        if existing and not force:
            raise dt.TransferError(
                f'目标 media 目录已有 {len(existing)} 个文件：{media_root}；'
                '确认覆盖请加 --force（会先把原 media 改名备份）')
        if existing:
            backup = media_root.with_name(f'media.bak-{dt.utc_stamp()}')
            media_root.rename(backup)
            self.stdout.write(f'原 media 已备份到 {backup}')
        media_root.mkdir(parents=True, exist_ok=True)
        count = 0
        for info in archive.infolist():
            if info.is_dir() or not info.filename.startswith('media/'):
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                raise dt.TransferError(f'备份包 media 含符号链接：{info.filename!r}')
            rel = dt.safe_zip_member(info.filename, prefix='media/')
            target = (media_root / rel).resolve()
            try:
                target.relative_to(media_root.resolve())
            except ValueError as exc:
                raise dt.TransferError(f'media 路径越界：{info.filename!r}') from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open('wb') as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            count += 1
        self.stdout.write(f'media 恢复完成：{count} 个文件')
        return count
