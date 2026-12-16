"""资金账户：个人（USER）归属不绑定产业字段。"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.industries.models import IndustryField
from apps.competition.stock.models import StockFundsAccount
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_stock_accounts'
register_competition_db(ALIAS)

User = get_user_model()


class StockAccountBindFieldTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='资金账户测试', code='STA', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.admin = User.objects.create_superuser(
            'acct_admin', 'acct_admin@example.com', 'adminpass123')
        self.owner = User.objects.create_user(
            'acct_owner', 'acct_owner@example.com', 'ownerpass123')
        self.field = IndustryField.objects.create(
            field_key='manufacturer_cash', name='制造业现金',
            field_type=IndustryField.FieldType.NUMBER, plugin_key='manufacturer')
        self.other_field = IndustryField.objects.create(
            field_key='other_cash', name='其他产业现金',
            field_type=IndustryField.FieldType.NUMBER, plugin_key='industry2')
        self.company = Company.objects.create(
            name='账户测试公司', industry_key='manufacturer')
        self.no_industry_company = Company.objects.create(name='未分配产业公司')
        self.other_company = Company.objects.create(
            name='其他产业公司', industry_key='industry2')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.base = f'/api/competitions/{self.competition.id}/stock/accounts'

    def tearDown(self):
        ctx.clear_request_context()

    def _create(self, name='账户A', **payload):
        body = {'name': name, **payload}
        return self.client.post(self.base, body, format='json')

    def test_user_account_ignores_bind_field(self):
        resp = self._create(ownerType='USER', userId=self.owner.id, bindFieldId=9)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.json()['bindFieldId'])
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.assertIsNone(StockFundsAccount.objects.get(name='账户A').bind_field_id)

    def test_company_account_keeps_bind_field(self):
        resp = self._create(
            ownerType='COMPANY', companyId=self.company.id, bindFieldId=self.field.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['bindFieldId'], self.field.id)

    def test_switching_company_to_user_clears_bind_field(self):
        resp = self._create(
            ownerType='COMPANY', companyId=self.company.id, bindFieldId=self.field.id)
        account_id = resp.json()['id']
        resp = self.client.patch(
            f'{self.base}/{account_id}',
            {'ownerType': 'USER', 'userId': self.owner.id, 'companyId': None},
            format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.json()['bindFieldId'])

    def test_company_bind_field_must_belong_to_company_industry(self):
        resp = self._create(
            ownerType='COMPANY', companyId=self.company.id,
            bindFieldId=self.other_field.id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('产业', resp.json()['message'])

    def test_company_bind_field_uses_own_industry_definition(self):
        own = IndustryField.objects.create(
            field_key='isolated_cash', name='制造业现金',
            field_type=IndustryField.FieldType.NUMBER,
            industry_key='manufacturer', plugin_key='manufacturer')
        other = IndustryField.objects.create(
            field_key='isolated_cash', name='其他产业现金',
            field_type=IndustryField.FieldType.NUMBER,
            industry_key='industry2', plugin_key='industry2')
        resp = self._create(
            '制造业账户', ownerType='COMPANY', companyId=self.company.id,
            bindFieldId=own.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['bindFieldId'], own.id)
        resp = self._create(
            '其他产业账户', ownerType='COMPANY', companyId=self.other_company.id,
            bindFieldId=other.id)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._create(
            '跨产业账户', ownerType='COMPANY', companyId=self.company.id,
            bindFieldId=other.id)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_company_bind_field_must_be_plain_numeric(self):
        text_field = IndustryField.objects.create(
            field_key='cash_text', name='文本现金', field_type=IndustryField.FieldType.TEXT,
            plugin_key='manufacturer')
        calc_field = IndustryField.objects.create(
            field_key='cash_calc', name='公式现金',
            field_type=IndustryField.FieldType.NUMBER, plugin_key='manufacturer',
            is_calculated=True, formula='cash_text * 2')
        for field in (text_field, calc_field):
            with self.subTest(field=field.field_key):
                resp = self._create(
                    f'账户_{field.field_key}',
                    ownerType='COMPANY', companyId=self.company.id,
                    bindFieldId=field.id)
                self.assertEqual(resp.status_code, 400, resp.content)

    def test_company_without_industry_cannot_bind_field(self):
        resp = self._create(
            ownerType='COMPANY', companyId=self.no_industry_company.id,
            bindFieldId=self.field.id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('产业', resp.json()['message'])

    def test_changing_company_with_invalid_existing_bind_rejected(self):
        resp = self._create(
            ownerType='COMPANY', companyId=self.company.id, bindFieldId=self.field.id)
        account_id = resp.json()['id']
        resp = self.client.patch(
            f'{self.base}/{account_id}',
            {'companyId': self.other_company.id}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._account().bind_field_id, self.field.id)

    def test_patching_user_account_cannot_set_bind_field(self):
        resp = self._create(ownerType='USER', userId=self.owner.id)
        account_id = resp.json()['id']
        resp = self.client.patch(
            f'{self.base}/{account_id}', {'bindFieldId': 9}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.json()['bindFieldId'])

    def _account(self, name='账户A'):
        ctx.set_competition_context(self.competition.id, ALIAS)
        return StockFundsAccount.objects.get(name=name)

    def test_company_account_ignores_cash_balance(self):
        """企业归属不手工填金额：只保留默认余额（运行时按绑定字段实时值）。"""
        resp = self._create(
            ownerType='COMPANY', companyId=self.company.id, cashBalance=123)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._account().cash_balance, Decimal('1000000'))

    def test_user_account_uses_cash_balance(self):
        resp = self._create(
            ownerType='USER', userId=self.owner.id, cashBalance=500)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._account().cash_balance, Decimal('500'))

    def test_patch_cash_balance_only_applies_to_user(self):
        company_id = self._create(
            ownerType='COMPANY', companyId=self.company.id).json()['id']
        resp = self.client.patch(
            f'{self.base}/{company_id}', {'cashBalance': 777}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._account().cash_balance, Decimal('1000000'))

        user_id = self._create(
            '账户B', ownerType='USER', userId=self.owner.id, cashBalance=100,
        ).json()['id']
        resp = self.client.patch(
            f'{self.base}/{user_id}', {'cashBalance': 777}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._account('账户B').cash_balance, Decimal('777'))
