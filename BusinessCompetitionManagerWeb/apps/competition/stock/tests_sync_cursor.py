"""股票同步游标：同一 updated_at 的行超过 limit 时必须按 (updated_at, id) 继续推进。

回归场景：6000 根 K 线里存在 500+ 行同时间戳组，旧游标只带 updated_at，续拉会原地返回
同一批 500 行（hasMore 恒 true），客户端打满 50 页且尾部 K 线永远同步不到。
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.common import context as ctx
from apps.competition.stock import services
from apps.competition.stock.models import Stock, StockCandle
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_stock_sync_cursor'
register_competition_db(ALIAS)
User = get_user_model()


class SyncCursorProgressTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='同步游标测试', code='SYNC', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.user = User.objects.create_superuser(
            'sync_admin', 'sync_admin@example.com', 'syncpass123')
        self.stock = Stock.objects.create(
            code='S1', name='同步测试股', total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=10, current_carbon=0,
            industry_avg_carbon=0, happiness=0, init_price=Decimal('10'),
            current_price=Decimal('10'), round=3,
        )

    def tearDown(self):
        ctx.clear_request_context()

    def _make_candles(self, count, *, fixed_time):
        StockCandle.objects.bulk_create([
            StockCandle(
                stock=self.stock, round=i, open=Decimal('10'), high=Decimal('11'),
                low=Decimal('9'), close=Decimal('10'), change_pct=Decimal('0'),
                volume=Decimal('1'),
            )
            for i in range(count)
        ])
        # 模拟批量落库：整批同一 updated_at
        StockCandle.objects.filter(stock=self.stock).update(updated_at=fixed_time)

    def test_same_timestamp_group_beyond_limit_advances_by_id(self):
        self._make_candles(1200, fixed_time=timezone.now() - timedelta(minutes=5))

        delivered = []
        since = None
        pages = 0
        payload = None
        while pages < 10:
            payload = services.build_sync_payload(
                user=self.user, since_raw=since, limit_raw=500,
                competition_id=self.competition.id)
            pages += 1
            delivered.extend(payload['candles'])
            if not payload['hasMore']:
                break
            since = payload['cursor']

        self.assertFalse(payload['hasMore'])
        self.assertEqual(pages, 3)  # 500 + 500 + 200，不再原地打满 50 页
        self.assertEqual(sorted(c['round'] for c in delivered), list(range(1200)))
        self.assertTrue(payload['cursor'])

    def test_cursor_is_parseable_and_next_mode_is_delta(self):
        self._make_candles(600, fixed_time=timezone.now() - timedelta(minutes=5))
        first = services.build_sync_payload(
            user=self.user, since_raw=None, limit_raw=500,
            competition_id=self.competition.id)
        self.assertEqual(first['mode'], 'snapshot')
        self.assertTrue(first['hasMore'])
        self.assertTrue(first['cursor'])
        self.assertIsNotNone(services.parse_sync_since(first['cursor']))
        second = services.build_sync_payload(
            user=self.user, since_raw=first['cursor'], limit_raw=500,
            competition_id=self.competition.id)
        self.assertEqual(second['mode'], 'delta')
        self.assertFalse(second['hasMore'])
        self.assertEqual(len(second['candles']), 100)

    def test_invalid_cursor_token_falls_back_to_snapshot(self):
        self.assertIsNone(services.parse_sync_since('v2.!!!not-valid!!!'))
        payload = services.build_sync_payload(
            user=self.user, since_raw='v2.!!!not-valid!!!', limit_raw=500,
            competition_id=self.competition.id)
        self.assertEqual(payload['mode'], 'snapshot')

    def test_legacy_iso_cursor_still_advances(self):
        old = timezone.now() - timedelta(minutes=1)
        self._make_candles(3, fixed_time=timezone.now())
        payload = services.build_sync_payload(
            user=self.user, since_raw=old.isoformat(), limit_raw=500,
            competition_id=self.competition.id)
        self.assertEqual(payload['mode'], 'delta')
        self.assertFalse(payload['hasMore'])
        self.assertEqual(len(payload['candles']), 3)


class LateCommitTests(TransactionTestCase):
    databases = {'default', ALIAS}

    def test_uncommitted_stock_change_reappears_after_paging(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from django.db import connections, transaction

        competition = Competition.objects.create(name='并发同步', code='LATE', db_name=ALIAS)
        ctx.set_competition_context(competition.id, ALIAS)
        self.addCleanup(ctx.clear_request_context)
        user = User.objects.create_superuser('stock_late', 'late@example.com', 'syncpass123')
        stock = Stock.objects.create(
            code='LATE', name='原名称', total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=10, current_carbon=0,
            industry_avg_carbon=0, happiness=0, init_price=Decimal('10'),
            current_price=Decimal('10'), round=3,
        )
        for i in range(3):
            StockCandle.objects.create(stock=stock, round=i, open=10, high=11,
                                       low=9, close=10, change_pct=0, volume=1)
        written, release = Event(), Event()

        def writer():
            try:
                with transaction.atomic(using=ALIAS):
                    Stock.objects.using(ALIAS).filter(pk=stock.pk).update(
                        name='新名称', updated_at=timezone.now())
                    written.set()
                    if not release.wait(15):
                        raise TimeoutError()
            finally:
                connections[ALIAS].close()

        def read(cursor=None):
            return services.build_sync_payload(user=user, competition_id=competition.id,
                                               since_raw=cursor, limit_raw=1)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(writer)
            try:
                self.assertTrue(written.wait(10))
                page = read()
                self.assertEqual(page['stocks'][0]['name'], '原名称')
                self.assertTrue(page['hasMore'])
                for _ in range(5):
                    if not page['hasMore']:
                        break
                    page = read(page['cursor'])
                self.assertFalse(page['hasMore'])
            finally:
                release.set()
            future.result()
        delta = read(page['cursor'])
        self.assertEqual(delta['stocks'][0]['name'], '新名称')
