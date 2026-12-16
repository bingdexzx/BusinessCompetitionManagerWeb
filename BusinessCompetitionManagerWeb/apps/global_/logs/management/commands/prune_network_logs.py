"""清理网络日志：按天 + 按条数双上限；整月过期分区直接 DROP，其余分批删除避免长锁。

用法：
    python manage.py prune_network_logs --days 30 --keep 200000
    python manage.py prune_network_logs --dry-run

分区表（logs_networklog_pYYYYMM）里整月早于保留截止日的分区直接 ``DROP TABLE``
（瞬时释放磁盘、零死元组、无需 VACUUM）；只有跨截止日的边界月份才走分批 DELETE。
"""

from datetime import date, timedelta

from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone


def _next_month(day: date) -> date:
    if day.month == 12:
        return day.replace(year=day.year + 1, month=1)
    return day.replace(month=day.month + 1)


def _partition_months(cur) -> list[tuple[str, date]]:
    """logs_networklog 的月度分区（logs_networklog_pYYYYMM）-> [(表名, 月初日期)]。"""
    cur.execute(
        'SELECT c.relname FROM pg_inherits i '
        'JOIN pg_class c ON c.oid = i.inhrelid '
        'JOIN pg_class p ON p.oid = i.inhparent '
        "WHERE p.relname = 'logs_networklog' "
        "  AND c.relname ~ '^logs_networklog_p[0-9]{6}$'")
    out: list[tuple[str, date]] = []
    for (name,) in cur.fetchall():
        digits = name.rsplit('_p', 1)[-1]
        try:
            year, month = int(digits[:4]), int(digits[4:])
            month_start = date(year, month, 1)
        except ValueError:
            continue
        if 1 <= month <= 12:
            out.append((name, month_start))
    return sorted(out, key=lambda item: item[1])


class Command(BaseCommand):
    help = '按留存策略清理网络日志（默认保留 30 天 / 最近 20 万条）'

    def add_arguments(self, parser):
        from django.conf import settings

        parser.add_argument('--days', type=int,
                            default=settings.NETWORK_LOG_RETENTION_DAYS,
                            help='保留最近 N 天（0 = 不限）')
        parser.add_argument('--keep', type=int,
                            default=settings.NETWORK_LOG_KEEP_ROWS,
                            help='最多保留 N 条（0 = 不限）')
        parser.add_argument('--batch', type=int, default=5000, help='每批删除条数')
        parser.add_argument('--dry-run', action='store_true', help='只统计不删除')

    def handle(self, *args, **options):
        from apps.global_.logs.models import NetworkLog

        days = max(0, options['days'])
        keep = max(0, options['keep'])
        batch = max(100, options['batch'])
        dry_run = options['dry_run']

        dropped: list[str] = []
        dropped_rows = 0
        if days and connection.vendor == 'postgresql':
            cutoff = timezone.now() - timedelta(days=days)
            dropped, dropped_rows = self._drop_expired_partitions(cutoff, dry_run)

        total = NetworkLog.objects.count()
        deleted = 0

        if days:
            cutoff = timezone.now() - timedelta(days=days)
            old_qs = NetworkLog.objects.filter(occurred_at__lt=cutoff)
            count = old_qs.count()
            self.stdout.write(f'[{days} 天前] 待删 {count} 条（当前共 {total} 条）')
            if not dry_run:
                deleted += self._delete_batches(old_qs, batch)

        if keep and NetworkLog.objects.count() > keep:
            extra = NetworkLog.objects.count() - keep
            self.stdout.write(f'[条数上限 {keep}] 超出 {extra} 条，从最旧开始删')
            if not dry_run:
                ids = list(
                    NetworkLog.objects.order_by('occurred_at')
                    .values_list('pk', flat=True)[:extra])
                for start in range(0, len(ids), batch):
                    chunk = ids[start:start + batch]
                    NetworkLog.objects.filter(pk__in=chunk).delete()
                    deleted += len(chunk)
                    self.stdout.write(f'  已删除 {deleted} 条')

        remaining = NetworkLog.objects.count()
        self.stdout.write(self.style.SUCCESS(
            f'完成：删除 {deleted + dropped_rows} 条'
            f'（其中整月过期分区 {len(dropped)} 个 / {dropped_rows} 条），剩余 {remaining} 条'))
        if not dry_run and (deleted or dropped):
            if connection.vendor == 'postgresql':
                # 清理后刷新统计信息，避免分区统计失真影响执行计划
                with connection.cursor() as cur:
                    cur.execute('ANALYZE logs_networklog')
                self.stdout.write('已执行 ANALYZE logs_networklog')

    def _drop_expired_partitions(self, cutoff, dry_run: bool) -> tuple[list[str], int]:
        """整月早于保留截止日的分区直接 DROP（瞬时释放空间，避免大量死元组）。"""
        from psycopg2 import sql as psql

        cutoff_date = timezone.localdate(cutoff)
        dropped: list[str] = []
        rows = 0
        with connection.cursor() as cur:
            expired = [
                (name, month_start)
                for name, month_start in _partition_months(cur)
                if _next_month(month_start) < cutoff_date
            ]
            for name, _month_start in expired:
                cur.execute(
                    psql.SQL('SELECT count(*) FROM {}').format(psql.Identifier(name)))
                rows += cur.fetchone()[0] or 0
                if not dry_run:
                    cur.execute(
                        psql.SQL('DROP TABLE IF EXISTS {}').format(psql.Identifier(name)))
                dropped.append(name)
        if dropped:
            action = '待删' if dry_run else '已删除'
            self.stdout.write(
                f'[整月过期分区] {action} {len(dropped)} 个（{rows} 条）：'
                + '，'.join(dropped))
        return dropped, rows

    @staticmethod
    def _delete_batches(qs, batch: int) -> int:
        deleted = 0
        while True:
            ids = list(qs.order_by('pk').values_list('pk', flat=True)[:batch])
            if not ids:
                break
            qs.model.objects.filter(pk__in=ids).delete()
            deleted += len(ids)
        return deleted
