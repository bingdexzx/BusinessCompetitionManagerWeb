"""轮次推进：混合轮次市场用 expectedRound=最大轮次校验，不能被落后股票误拒。"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.stock.engine import StockError, advance_round
from apps.competition.stock.models import Stock
from apps.competition.stock.scheduling import run_due
from apps.global_.competitions.models import Competition, StockAdvanceSchedule
from apps.global_.competitions.services import transition_competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_stock_advance'
register_competition_db(ALIAS)


class StockAdvanceRoundTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='轮次推进测试', code='ADV', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.new = self._stock('NEW', round_no=5)
        self.old = self._stock('OLD', round_no=3)

    def tearDown(self):
        ctx.clear_request_context()

    def _stock(self, code, round_no):
        return Stock.objects.create(
            code=code, name=code, total_shares=Decimal('1000000'),
            init_net_profit=Decimal('100000'), industry_pe=10, current_carbon=0,
            industry_avg_carbon=0, happiness=0, init_price=Decimal('10'),
            current_price=Decimal('10'), round=round_no,
        )

    def test_expected_round_is_market_max_not_every_stock(self):
        advance_round(self.competition.id, expected_round=5)
        self.assertEqual(
            sorted(s.round for s in Stock.objects.all()), [4, 6])

    def test_stale_expected_round_is_rejected(self):
        advance_round(self.competition.id, expected_round=5)
        with self.assertRaises(StockError):
            advance_round(self.competition.id, expected_round=5)

    def _manager(self):
        self.competition.status = Competition.Status.RUNNING
        self.competition.save(update_fields=['status'])
        self.admin = get_user_model().objects.create_user(
            username='director', email='director@example.test', is_superuser=True)
        self.client = APIClient(HTTP_HOST='127.0.0.1')
        self.client.force_authenticate(self.admin)
        self.url = f'/api/competitions/{self.competition.pk}/stock/round/auto'

    def _start(self, seconds=60):
        return self.client.post(self.url, {'enabled': True, 'intervalSeconds': seconds}, format='json')

    def _due(self):
        StockAdvanceSchedule.objects.update(next_at=timezone.now() - timedelta(hours=1))
        run_due()
        return StockAdvanceSchedule.objects.get()

    def test_schedule_and_manual_are_mutually_exclusive(self):
        self._manager()
        for invalid in (9, 86401, 10.5, True, None):
            self.assertEqual(self._start(invalid).status_code, 400)
        response = self._start()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self._start().status_code, 409)
        manual = self.url.replace('/auto', '/advance')
        self.assertEqual(self.client.post(manual, {}, format='json').status_code, 409)
        run_due()
        self.new.refresh_from_db(using=ALIAS)
        self.assertEqual(self.new.round, 5)
        plan = self._due()
        self.assertGreater(plan.next_at, timezone.now(), plan.last_error)
        self.assertEqual(plan.expected_round, 6)
        run_due()
        self.new.refresh_from_db(using=ALIAS)
        self.assertEqual(self.new.round, 6)
        self.assertTrue(self.client.get(self.url).json()['enabled'])
        self.assertFalse(self.client.post(self.url, {'enabled': False}, format='json').json()['enabled'])
        self.assertEqual(self.client.post(manual, {'expectedRound': 6}, format='json').status_code, 200)

    def test_schedule_stops_on_settlement(self):
        self._manager()
        self.assertEqual(self._start().status_code, 200)
        transition_competition(self.competition, 'SETTLING', actor=self.admin)
        self.assertFalse(self.client.get(self.url).json()['enabled'])
        self.assertEqual(self._start().status_code, 400)

    def test_stale_schedule_stops_without_replaying(self):
        self._manager()
        self.assertEqual(self._start().status_code, 200)
        Stock.objects.using(ALIAS).filter(pk=self.new.pk).update(round=6)
        plan = self._due()
        self.assertIsNone(plan.next_at)
        self.assertTrue(plan.last_error)
        self.new.refresh_from_db(using=ALIAS)
        self.assertEqual(self.new.round, 6)

    def test_schedule_rechecks_permissions(self):
        self._manager()
        self.assertEqual(self._start().status_code, 200)
        self.admin.is_superuser = False
        self.admin.save(update_fields=['is_superuser'])
        self.assertEqual(self._start().status_code, 403)
        self.assertIsNone(self._due().next_at)
