"""归档比赛库：pg_dump 成功后 DROP 比赛库，保留全局库元数据与转储路径。

归档后比赛 API 返回 410；需要恢复时用 pg_restore + 清空 archived_at。
"""

from pathlib import Path

import psycopg2
from psycopg2 import sql

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone

from apps.global_.competitions.models import Competition
from apps.global_.packages import data_transfer as dt


class Command(BaseCommand):
    help = '归档已结束比赛：导出比赛库后删除数据库'

    def add_arguments(self, parser):
        parser.add_argument('--cid', type=int, required=True, help='比赛 ID')
        parser.add_argument('--out', help='转储文件路径（默认 backup/<db_name>-<时间>.dump）')
        parser.add_argument('--yes', action='store_true', help='确认执行（必须）')
        parser.add_argument('--force', action='store_true', help='允许非 CLOSED 比赛也归档')
        parser.add_argument('--dry-run', action='store_true', help='只打印计划')
        parser.add_argument('--pg-host', help='PostgreSQL 直连主机')
        parser.add_argument('--pg-port', help='PostgreSQL 直连端口')
        parser.add_argument('--pg-user', help='PostgreSQL 用户')
        parser.add_argument('--pg-password', help='PostgreSQL 密码（建议用 PGPASSWORD）')
        parser.add_argument('--pg-dump', help='pg_dump 可执行文件路径')

    def handle(self, *args, **options):
        if not options.get('yes') and not options.get('dry_run'):
            raise CommandError('归档会删除比赛库，必须加 --yes')
        competition = Competition.objects.using('default').filter(pk=options['cid']).first()
        if competition is None:
            raise CommandError(f'比赛不存在：{options["cid"]}')
        if competition.archived_at:
            raise CommandError(f'比赛已归档：{competition.archived_at.isoformat()}')
        if competition.status != Competition.Status.CLOSED and not options.get('force'):
            raise CommandError('只允许归档已结束（CLOSED）的比赛；确认要归档请加 --force')
        if competition.rules_frozen:
            raise CommandError('比赛处于规则变更冻结窗口，不能归档')
        db_name = (competition.db_name or '').strip()
        if not db_name:
            raise CommandError('比赛没有 db_name，无法归档')

        endpoint = dt.direct_endpoint(
            host=options.get('pg_host'), port=options.get('pg_port'),
            user=options.get('pg_user'), password=options.get('pg_password'))
        dt._check_dbname(db_name)
        if not dt.database_exists(endpoint, db_name):
            raise CommandError(f'比赛库不存在：{db_name}')

        out = Path(options.get('out') or (
            Path(settings.REPO_ROOT) / 'backup'
            / f'{db_name}-{dt.utc_stamp()}.dump'))
        if out.exists() and not options.get('force'):
            raise CommandError(f'目标文件已存在：{out}；加 --force 覆盖')
        out.parent.mkdir(parents=True, exist_ok=True)

        if options.get('dry_run'):
            self.stdout.write(f'将导出 {db_name} → {out}，成功后 DROP DATABASE')
            return

        pg_dump = dt.find_pg_tool('pg_dump', options.get('pg_dump'))
        self.stdout.write(f'导出 {db_name} → {out}')
        dt.dump_database(endpoint, db_name, out, pg_dump)
        if not out.exists() or out.stat().st_size <= 0:
            raise CommandError(f'转储文件为空，未删除数据库：{out}')

        connections.close_all()
        admin = psycopg2.connect(
            dbname='postgres', user=endpoint.user, password=endpoint.password,
            host=endpoint.host, port=endpoint.port, connect_timeout=10,
        )
        try:
            admin.autocommit = True
            with admin.cursor() as cursor:
                cursor.execute(
                    'SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                    'WHERE datname = %s AND pid <> pg_backend_pid()',
                    [db_name],
                )
                cursor.execute(
                    sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(db_name)))
        finally:
            admin.close()

        Competition.objects.using('default').filter(pk=competition.pk).update(
            archived_at=timezone.now(),
            archived_dump=str(out),
            rules_frozen=False,
            rules_frozen_at=None,
        )
        self.stdout.write(self.style.SUCCESS(f'已归档比赛 {competition.pk}，转储 {out}'))
