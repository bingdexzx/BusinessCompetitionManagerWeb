"""批量数据表接口：一次返回当前用户可见公司的某张表（仪表盘聚合页去 N+1 用）。

语义与单公司 ``/companies/{id}/tables/{table}`` 一致：只含启用中的字段、按公司产业隔离、
值/版本按财年行展开；可见范围与公司列表一致。
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_batch_tables'
register_competition_db(ALIAS)

User = get_user_model()


class CompanyBatchTablesTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='批量表测试赛', code='BATCH', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)

        self.superuser = User.objects.create_superuser(
            'batch_admin', 'batch_admin@example.com', 'batchpass123')
        self.admin = User.objects.create_user(
            'batch_mgr', 'batch_mgr@example.com', 'batchpass123')

        self.auto_company = Company.objects.create(name='汽车公司', industry_key='auto')
        self.steel_company = Company.objects.create(name='钢铁公司', industry_key='steel')
        CompetitionMembership.objects.create(
            user=self.admin, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[self.auto_company.id])

        self.year = FiscalYear.objects.create(year=1, status=FiscalYear.Status.OPEN)

        self.cash = IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY, industry_key='auto')
        self.shared = IndustryField.objects.create(
            field_key='shared_entity', name='通用实体', field_type=IndustryField.FieldType.TEXT,
            data_table=IndustryField.DataTable.ENTITY)
        self.steel_only = IndustryField.objects.create(
            field_key='steel_out', name='钢产量', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY, industry_key='steel')
        self.loan = IndustryField.objects.create(
            field_key='loan', name='贷款', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.FINANCE, industry_key='auto')
        self.disabled = IndustryField.objects.create(
            field_key='hidden', name='停用字段', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY, industry_key='auto',
            meta={'active': False})

        CompanyFieldValue.objects.create(
            company=self.auto_company, field_key='cash', fiscal_year=None,
            value='100', version=2)
        CompanyFieldValue.objects.create(
            company=self.auto_company, field_key='loan', fiscal_year=self.year,
            value='500', version=1)
        CompanyFieldValue.objects.create(
            company=self.steel_company, field_key='steel_out', fiscal_year=None,
            value='42', version=1)

    def _get(self, table, user=None, cid=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client.get(f'/api/competitions/{cid or self.cid}/companies/tables/{table}')

    def test_entity_table_returns_all_visible_companies_with_isolated_fields(self):
        response = self._get('entity', user=self.superuser)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['table'], 'entity')
        items = {item['company']['id']: item for item in data['items']}
        self.assertEqual(set(items), {self.auto_company.id, self.steel_company.id})

        auto_fields = {f['key']: f for f in items[self.auto_company.id]['fields']}
        self.assertIn('cash', auto_fields)
        self.assertIn('shared_entity', auto_fields)
        self.assertNotIn('steel_out', auto_fields)
        self.assertNotIn('loan', auto_fields)      # 另一张表
        self.assertNotIn('hidden', auto_fields)    # 停用字段
        self.assertEqual(auto_fields['cash']['values'], {'null': '100'})
        self.assertEqual(auto_fields['cash']['versions'], {'null': 2})
        self.assertEqual(items[self.auto_company.id]['company']['name'], '汽车公司')

        steel_fields = {f['key'] for f in items[self.steel_company.id]['fields']}
        self.assertIn('steel_out', steel_fields)
        self.assertIn('shared_entity', steel_fields)
        self.assertNotIn('cash', steel_fields)

    def test_finance_table_expands_values_by_fiscal_year(self):
        response = self._get('finance', user=self.superuser)
        self.assertEqual(response.status_code, 200)
        items = {item['company']['id']: item for item in response.json()['items']}
        auto_fields = {f['key']: f for f in items[self.auto_company.id]['fields']}
        self.assertEqual(set(auto_fields), {'loan'})
        self.assertEqual(auto_fields['loan']['values'], {str(self.year.id): '500'})
        self.assertEqual(auto_fields['loan']['versions'], {str(self.year.id): 1})
        self.assertEqual(items[self.steel_company.id]['fields'], [])

    def test_batch_respects_company_visibility_of_current_user(self):
        response = self._get('entity', user=self.admin)
        self.assertEqual(response.status_code, 200)
        items = response.json()['items']
        self.assertEqual([item['company']['id'] for item in items], [self.auto_company.id])

    def test_batch_requires_authentication(self):
        response = self._get('entity')
        self.assertIn(response.status_code, (401, 403))
