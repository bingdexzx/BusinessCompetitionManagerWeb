"""全站数据导出：全局库 + 所有比赛库 + media，打包成一个 zip。"""

from __future__ import annotations

from pathlib import Path

import django
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.common.tempdirs import temporary_dir
from apps.global_.competitions.models import Competition
from apps.global_.packages import data_transfer as dt


class Command(BaseCommand):
    help = '导出整站数据（全局库 + 全部比赛库 + media）到备份 zip'

    def add_arguments(self, parser):
        parser.add_argument('--out', '-o', help='输出 zip 路径（默认 backup/bcm-data-<时间>.zip）')
        parser.add_argument('--no-media', action='store_true', help='不包含 media 上传文件')
        parser.add_argument('--force', action='store_true', help='输出文件已存在时覆盖')
        parser.add_argument('--allow-missing-db', action='store_true',
                            help='比赛库不存在时跳过而不是失败')
        parser.add_argument('--dry-run', action='store_true', help='只打印计划，不导出')
        parser.add_argument('--pg-host', help='PostgreSQL 直连主机（默认读 DATABASES_HOST）')
        parser.add_argument('--pg-port', help='PostgreSQL 直连端口（默认自动避开 PgBouncer 6432）')
        parser.add_argument('--pg-user', help='PostgreSQL 用户')
        parser.add_argument('--pg-password', help='PostgreSQL 密码（也可用 PGPASSWORD 环境变量）')
        parser.add_argument('--pg-dump', help='pg_dump 可执行文件路径')

    def handle(self, *args, **options):
        try:
            self._run(options)
        except dt.TransferError as exc:
            raise CommandError(str(exc)) from exc

    def _run(self, options) -> None:
        endpoint = dt.direct_endpoint(
            host=options.get('pg_host'), port=options.get('pg_port'),
            user=options.get('pg_user'), password=options.get('pg_password'))
        pg_dump = dt.find_pg_tool('pg_dump', options.get('pg_dump'))
        self.stdout.write(f'PostgreSQL：{endpoint.label()}（{dt.tool_version(pg_dump)}）')
        if endpoint.password and options.get('pg_password'):
            self.stdout.write(self.style.WARNING('提示：建议用 PGPASSWORD 环境变量传密码，避免进入 shell 历史'))

        global_db = settings.DATABASES['default']['NAME']
        dt._check_dbname(global_db)
        if not dt.database_exists(endpoint, global_db):
            raise dt.TransferError(f'源全局库不存在：{global_db}')

        self.stdout.write('读取比赛清单…')
        competitions = list(
            Competition.objects.using('default')
            .order_by('id')
            .values('id', 'code', 'name', 'db_name')
        )
        comps: list[dict] = []
        skipped: list[dict] = []
        for row in competitions:
            db_name = str(row.get('db_name') or '').strip()
            if not db_name:
                skipped.append({'id': row['id'], 'code': row['code'], 'db_name': ''})
                continue
            dt._check_dbname(db_name)
            if not dt.database_exists(endpoint, db_name):
                if options.get('allow_missing_db'):
                    skipped.append({'id': row['id'], 'code': row['code'], 'db_name': db_name})
                    continue
                raise dt.TransferError(
                    f'比赛 {row["id"]}（{row["code"]}）的数据库不存在：{db_name}；'
                    '如确认可跳过，加 --allow-missing-db')
            comps.append({
                'id': row['id'], 'code': row['code'], 'name': row['name'],
                'db_name': db_name,
            })

        media_root = Path(settings.MEDIA_ROOT)
        include_media = not options.get('no_media')
        media_count, media_bytes = dt.media_stats(media_root) if include_media else (0, 0)
        media_info = {
            'included': include_media,
            'root': 'media',
            'files': media_count,
            'bytes': media_bytes,
        }

        out = Path(options.get('out') or (
            Path(settings.REPO_ROOT) / 'backup' / f'bcm-data-{dt.utc_stamp()}.zip'))
        out = out.expanduser()
        if out.exists() and not options.get('force'):
            raise dt.TransferError(f'输出文件已存在：{out}（加 --force 覆盖）')

        self.stdout.write(
            f'计划导出：全局库 {global_db} + {len(comps)} 个比赛库'
            + (f' + media {media_count} 个文件（{media_bytes / 1024 / 1024:.1f} MB）'
               if include_media else '（不含 media）'))
        if skipped:
            self.stdout.write(f'将跳过 {len(skipped)} 个未建库的比赛')
        if options.get('dry_run'):
            self.stdout.write(self.style.SUCCESS('dry-run：未执行导出'))
            return

        with temporary_dir('bcm-export-') as tmp:
            tmp_dir = Path(tmp)
            dump_dir = tmp_dir / 'db'
            dump_dir.mkdir()
            manifest: dict = {
                'format_version': dt.FORMAT_VERSION,
                'created_at': dt.iso_now(),
                'app_version': getattr(settings, 'APP_VERSION', ''),
                'django_version': django.get_version(),
                'source_global_db': global_db,
                'pg_dump_version': dt.tool_version(pg_dump),
                'competitions': [],
                'skipped_competitions': skipped,
                'media': media_info,
            }

            self.stdout.write('导出全局库…')
            global_dump = dump_dir / 'global.dump'
            dt.dump_database(endpoint, global_db, global_dump, pg_dump)
            manifest['global'] = {
                'dump': 'db/global.dump',
                'sha256': dt.sha256_file(global_dump),
                'size': global_dump.stat().st_size,
            }

            files: list[tuple[Path, str]] = [(global_dump, 'db/global.dump')]
            for comp in comps:
                db_name = comp['db_name']
                self.stdout.write(f'导出比赛库 {db_name}…')
                dump_path = dump_dir / f'{db_name}.dump'
                dt.dump_database(endpoint, db_name, dump_path, pg_dump)
                entry = {
                    **comp,
                    'dump': f'db/{db_name}.dump',
                    'sha256': dt.sha256_file(dump_path),
                    'size': dump_path.stat().st_size,
                }
                manifest['competitions'].append(entry)
                files.append((dump_path, entry['dump']))

            if include_media and media_root.exists():
                self.stdout.write('打包 media…')
                rel_base = media_root.resolve()
                for path in dt.iter_media_files(media_root):
                    try:
                        rel = path.resolve().relative_to(rel_base)
                    except ValueError:
                        continue
                    files.append((path, f'media/{rel.as_posix()}'))

            dt.write_zip(out, files, manifest=manifest,
                         extra={'RESTORE.md': dt.build_restore_notes(manifest)})

        digest = dt.sha256_file(out)
        size_mb = out.stat().st_size / 1024 / 1024
        self.stdout.write(self.style.SUCCESS(
            f'导出完成：{out}\n'
            f'  大小 {size_mb:.1f} MB，sha256 {digest}\n'
            f'  全局库 1 个、比赛库 {len(comps)} 个、media {media_count} 个文件'))
