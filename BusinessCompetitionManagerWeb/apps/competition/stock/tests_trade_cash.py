"""股票买卖后：个人账户现金 / 公司绑定产业字段同步增减。"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.stock import engine
from apps.competition.stock.models import (
    Stock, StockFundsAccount, StockHolding, StockOrder,
)
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_stock_cash'
register_competition_db(ALIAS)

User = get_user_model()


class TradeCashSettlementTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='成交资金测试', code='CASH', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.user = User.objects.create_user(
            'cash_user', 'cash_user@example.com', 'cashpass123')
        self.company = Company.objects.create(
            name='现金公司', industry_key='manufacturer')
        self.field = IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            plugin_key='manufacturer')
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', fiscal_year=None,
            value='100000', version=1)

        self.company_account = StockFundsAccount.objects.create(
            name='公司资金账户', owner_type='COMPANY', company_id=self.company.id,
            cash_balance=Decimal('0'), bind_field_id=self.field.id)
        self.user_account = StockFundsAccount.objects.create(
            name='个人资金账户', owner_type='USER', user_id=self.user.id,
            cash_balance=Decimal('50000'))
        self.stock = Stock.objects.create(
            code='CASH1', name='现金测试', total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=10,
            current_carbon=0, industry_avg_carbon=0, happiness=0,
            init_price=Decimal('10'), current_price=Decimal('10'), round=0,
        )
        # 个人账户初始持有 100 股（成本 5）
        StockHolding.objects.create(
            funds_account=self.user_account, stock=self.stock,
            shares=Decimal('100'), cost_price=Decimal('5'),
        )

    def tearDown(self):
        ctx.clear_request_context()

    def _order(self, account, side, qty, price):
        return StockOrder.objects.create(
            stock=self.stock, funds_account=account, side=side,
            price=price, quantity=qty, amount=price * qty,
            status='PENDING', round=self.stock.round,
        )

    def _field_value(self):
        return Decimal(str(engine.resolve_field_value_or_default(
            self.company.id, self.field.id)))

    def test_buy_sell_updates_user_cash_and_company_bound_field(self):
        # 第 1 轮：公司买入 100 股，个人卖出 100 股 → 公司字段 -1000，个人现金 +1000
        price = self.stock.current_price
        self._order(self.company_account, 'BUY', Decimal('100'), price)
        self._order(self.user_account, 'SELL', Decimal('100'), price)
        engine.advance_round(self.competition.id, market_maker={'enabled': False})

        self.stock.refresh_from_db()
        self.company_account.refresh_from_db()
        self.user_account.refresh_from_db()
        self.assertEqual(self._field_value(), Decimal('100000') - Decimal('100') * price)
        self.assertEqual(self.company_account.cash_balance, self._field_value())
        self.assertEqual(
            self.user_account.cash_balance, Decimal('50000') + Decimal('100') * price)
        # 持仓转移
        company_hold = StockHolding.objects.get(
            funds_account=self.company_account, stock=self.stock)
        user_hold = StockHolding.objects.get(
            funds_account=self.user_account, stock=self.stock)
        self.assertEqual(company_hold.shares, Decimal('100'))
        self.assertEqual(user_hold.shares, Decimal('0'))

        # 第 2 轮：公司卖出 50 股，个人买入 50 股 → 公司字段 +50*价格，个人现金 -50*价格
        price = self.stock.current_price
        self._order(self.user_account, 'BUY', Decimal('50'), price)
        self._order(self.company_account, 'SELL', Decimal('50'), price)
        engine.advance_round(self.competition.id, market_maker={'enabled': False})

        self.company_account.refresh_from_db()
        self.user_account.refresh_from_db()
        after_field = self._field_value()
        self.assertEqual(after_field, Decimal('99000') + Decimal('50') * price)
        self.assertEqual(self.company_account.cash_balance, after_field)
        self.assertEqual(
            self.user_account.cash_balance, Decimal('51000') - Decimal('50') * price)
        self.assertEqual(
            StockHolding.objects.get(
                funds_account=self.company_account, stock=self.stock).shares,
            Decimal('50'),
        )
        self.assertEqual(
            StockHolding.objects.get(
                funds_account=self.user_account, stock=self.stock).shares,
            Decimal('50'),
        )
