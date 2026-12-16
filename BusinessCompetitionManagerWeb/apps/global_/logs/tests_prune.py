"""网络日志清理：整月过期分区直接 DROP（瞬时、无死元组），边界行才分批 DELETE。"""

from datetime import datetime, timezone as dt_timezone

from django.core.management import call_command
from django.db import connection
from django.test import TestCase

from apps.global_.logs.models import NetworkLog


class PruneNetworkLogsTests(TestCase):
    databases = {'default'}

    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('仅 PostgreSQL 分区表')
        with connection.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM pg_partitioned_table "
                "WHERE partrelid = 'logs_networklog'::regclass")
            if cur.fetchone() is None:
                self.skipTest('logs_networklog 未分区')
            cur.execute(
                'CREATE TABLE IF NOT EXISTS logs_networklog_p202001 '
                'PARTITION OF logs_networklog '
                "FOR VALUES FROM ('2020-01-01') TO ('2020-02-01')")

    def _regclass(self, name: str):
        with connection.cursor() as cur:
            cur.execute('SELECT to_regclass(%s)', [name])
            return cur.fetchone()[0]

    def test_expired_month_partition_is_dropped(self):
        old = NetworkLog.objects.create(
            trace_id='old', method='GET', path='/api/old', status=200)
        NetworkLog.objects.filter(pk=old.pk).update(
            occurred_at=datetime(2020, 1, 15, tzinfo=dt_timezone.utc))
        fresh = NetworkLog.objects.create(
            trace_id='new', method='GET', path='/api/new', status=200)

        # TestCase 把整个用例包在事务里，外键是 DEFERRABLE INITIALLY DEFERRED：
        # 先把挂起的约束触发器结算掉，否则 DROP TABLE 报 pending trigger events。
        with connection.cursor() as cur:
            cur.execute('SET CONSTRAINTS ALL IMMEDIATE')
        call_command('prune_network_logs', days=30, keep=0)

        self.assertIsNone(self._regclass('logs_networklog_p202001'))
        self.assertFalse(NetworkLog.objects.filter(pk=old.pk).exists())
        self.assertTrue(NetworkLog.objects.filter(pk=fresh.pk).exists())

    def test_dry_run_keeps_expired_partition(self):
        call_command('prune_network_logs', days=30, keep=0, dry_run=True)
        self.assertIsNotNone(self._regclass('logs_networklog_p202001'))
