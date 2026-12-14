"""队长用本队公司资金账户下单（业务规则，不依赖 act.companies）。"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.stock.models import Stock, StockFundsAccount
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.teams.models import Team
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_stock_captain'
register_competition_db(ALIAS)

User = get_user_model()


class CaptainOrderAccountTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='队长下单测试', code='CAPT', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.captain = User.objects.create_user(
            'stock_captain', 'stock_captain@example.com', 'CaptainPass123')
        self.mate = User.objects.create_user(
            'stock_mate', 'stock_mate@example.com', 'MatePass123')
        for user in (self.captain, self.mate):
            CompetitionMembership.objects.create(
                user=user, competition=self.competition,
                identity=CompetitionMembership.Identity.PLAYER, is_active=True)
        self.company = Company.objects.create(name='队长公司', industry_key='manufacturer')
        Team.objects.create(
            competition=self.competition, name='队长队伍',
            captain=self.captain, company_id=self.company.id)
        self.company_account = StockFundsAccount.objects.create(
            name='公司资金账户', owner_type='COMPANY', company_id=self.company.id,
            cash_balance=Decimal('100000'))
        self.captain_personal = StockFundsAccount.objects.create(
            name='队长个人账户', owner_type='USER', user_id=self.captain.id,
            cash_balance=Decimal('100000'))
        self.mate_personal = StockFundsAccount.objects.create(
            name='队员个人账户', owner_type='USER', user_id=self.mate.id,
            cash_balance=Decimal('100000'))
        self.stock = Stock.objects.create(
            code='CAP1', name='队长测试股', total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=10,
            current_carbon=0, industry_avg_carbon=0, happiness=0,
            init_price=Decimal('10'), current_price=Decimal('10'), round=0,
        )
        self.base = f'/api/competitions/{self.competition.id}/stock/orders'
        self.client = APIClient()

    def tearDown(self):
        ctx.clear_request_context()

    def _order(self, user, **extra):
        self.client.force_authenticate(user)
        return self.client.post(self.base, {
            'code': self.stock.code, 'side': 'BUY', 'price': '10', 'quantity': '1',
            **extra,
        }, format='json')

    def test_captain_defaults_to_company_account(self):
        ctx.set_competition_context(self.competition.id, ALIAS)
        resp = self._order(self.captain)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['fundsAccountId'], self.company_account.id)

    def test_captain_explicit_company_account_allowed(self):
        ctx.set_competition_context(self.competition.id, ALIAS)
        resp = self._order(self.captain, fundsAccountId=self.company_account.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['fundsAccountId'], self.company_account.id)

    def test_non_captain_cannot_order_company_account(self):
        ctx.set_competition_context(self.competition.id, ALIAS)
        resp = self._order(self.mate, fundsAccountId=self.company_account.id)
        self.assertEqual(resp.status_code, 403)

    def test_non_captain_defaults_to_personal_account(self):
        ctx.set_competition_context(self.competition.id, ALIAS)
        resp = self._order(self.mate)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['fundsAccountId'], self.mate_personal.id)
