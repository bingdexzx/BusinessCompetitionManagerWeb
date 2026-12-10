"""轮次推进：混合轮次市场用 expectedRound=最大轮次校验，不能被落后股票误拒。"""

from decimal import Decimal

from django.test import TestCase

from apps.common import context as ctx
from apps.competition.stock.engine import StockError, advance_round
from apps.competition.stock.models import Stock
from apps.global_.competitions.models import Competition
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
