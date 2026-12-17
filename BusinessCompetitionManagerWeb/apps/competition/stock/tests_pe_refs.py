"""行业 PE：多选「公司 × 产业字段」求平均（引擎 + 管理端接口）。"""

from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.stock import engine, fields, services
from apps.competition.stock.models import Stock
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_stock_pe'
register_competition_db(ALIAS)

User = get_user_model()


class StockPeRefsTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='PE 多选测试', code='PES', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.company = Company.objects.create(name='北安制造')
        self.other = Company.objects.create(name='海湾重工')
        self.field_a = IndustryField.objects.create(
            field_key='pe_a', name='市盈率A', field_type=IndustryField.FieldType.NUMBER,
            default_value=10,
        )
        self.field_b = IndustryField.objects.create(
            field_key='pe_b', name='市盈率B', field_type=IndustryField.FieldType.NUMBER,
            default_value=20,
        )
        CompanyFieldValue.objects.create(
            company=self.company, field_key='pe_a', fiscal_year=None, value=12, version=1)
        CompanyFieldValue.objects.create(
            company=self.other, field_key='pe_b', fiscal_year=None, value=18, version=1)

    def tearDown(self):
        ctx.clear_request_context()

    def _stock(self, refs, industry_pe=5, code='PE1'):
        return Stock.objects.create(
            code=code, name=code, total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=industry_pe,
            current_carbon=0, industry_avg_carbon=0, happiness=0,
            init_price=Decimal('10'), current_price=Decimal('10'), round=0,
            pe_field_refs=refs,
        )

    def test_resolve_effective_pbs_averages_selected_fields(self):
        stock = self._stock([
            {'companyId': self.company.id, 'fieldId': self.field_a.id},
            {'companyId': self.other.id, 'fieldId': self.field_b.id},
        ])
        self.assertEqual(engine.resolve_effective_pbs([stock])[stock.id], 15.0)

    def test_resolve_effective_pbs_returns_none_without_values(self):
        stock = self._stock([], industry_pe=7)
        self.assertIsNone(engine.resolve_effective_pbs([stock])[stock.id])
        # 字段不存在 / 无有效值同样返回 None（推进轮次时随机 0-20）
        missing = self._stock(
            [{'companyId': 9999, 'fieldId': 9999}], industry_pe=6, code='PE2')
        self.assertIsNone(engine.resolve_effective_pbs([missing])[missing.id])

    def test_apply_pb_round_updates_pe_and_init_price(self):
        stock = self._stock([
            {'companyId': self.company.id, 'fieldId': self.field_a.id},
            {'companyId': self.other.id, 'fieldId': self.field_b.id},
        ])
        engine.apply_pb_round(stock)
        stock.refresh_from_db()
        self.assertEqual(stock.industry_pe, 15.0)
        expected = engine.compute_init_price(
            stock.init_net_profit, stock.total_shares, 15.0)
        self.assertEqual(stock.init_price, Decimal(str(expected)))

    def test_apply_pb_round_randomizes_pe_without_fields(self):
        stock = self._stock([], industry_pe=7)
        with mock.patch.object(fields, 'random_pe', return_value=3.5):
            engine.apply_pb_round(stock)
        stock.refresh_from_db()
        self.assertEqual(stock.industry_pe, 3.5)
        expected = engine.compute_init_price(
            stock.init_net_profit, stock.total_shares, 3.5)
        self.assertEqual(stock.init_price, Decimal(str(expected)))

    def test_build_pe_field_options_lists_company_field_values(self):
        items = services.build_pe_field_options()
        values = {
            (item['companyId'], item['fieldId']): item['value'] for item in items
        }
        self.assertEqual(values[(self.company.id, self.field_a.id)], 12.0)
        self.assertEqual(values[(self.other.id, self.field_b.id)], 18.0)
        # 公司没有字段值时回退字段默认值（仍可被选作 PE 来源）
        self.assertEqual(values[(self.company.id, self.field_b.id)], 20.0)


class StockPeAdminApiTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='PE 接口测试', code='PEA', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.admin = User.objects.create_superuser(
            'pe_admin', 'pe_admin@example.com', 'adminpass123')
        self.field = IndustryField.objects.create(
            field_key='pe_api', name='市盈率', field_type=IndustryField.FieldType.NUMBER,
            default_value=10,
        )
        self.company = Company.objects.create(name='接口公司')
        CompanyFieldValue.objects.create(
            company=self.company, field_key='pe_api', fiscal_year=None, value=12, version=1)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.base = f'/api/competitions/{self.competition.id}/stock'

    def tearDown(self):
        ctx.clear_request_context()

    def test_create_uses_pe_refs_average(self):
        resp = self.client.post(f'{self.base}/stocks', {
            'code': 'PEA1', 'name': '接口股', 'totalShares': 1000,
            'initNetProfit': 1000, 'initPrice': 10, 'currentPrice': 10,
            'peFieldRefs': [{'companyId': self.company.id, 'fieldId': self.field.id}],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()['industryPe'], 12.0)
        self.assertEqual(
            resp.json()['peFieldRefs'],
            [{'companyId': self.company.id, 'fieldId': self.field.id}],
        )

    def test_patch_recomputes_pe_and_rejects_bad_refs(self):
        stock = Stock.objects.create(
            code='PEA2', name='接口股2', total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=5, current_carbon=0,
            industry_avg_carbon=0, happiness=0, init_price=Decimal('10'),
            current_price=Decimal('10'), round=0,
        )
        url = f'{self.base}/stocks/{stock.code}'
        resp = self.client.patch(url, {
            'peFieldRefs': [{'companyId': self.company.id, 'fieldId': self.field.id}],
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['industryPe'], 12.0)

        bad = self.client.patch(url, {'peFieldRefs': 'oops'}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertIn('peFieldRefs', bad.json()['message'])

    def test_create_without_refs_uses_random_pe(self):
        resp = self.client.post(f'{self.base}/stocks', {
            'code': 'PEA3', 'name': '随机PE股', 'totalShares': 1000,
            'initNetProfit': 1000, 'initPrice': 10, 'currentPrice': 10,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        pe = float(resp.json()['industryPe'])
        self.assertGreaterEqual(pe, 0)
        self.assertLessEqual(pe, 20)

    def test_clear_pe_refs_falls_back_to_random(self):
        stock = Stock.objects.create(
            code='PEA4', name='清空PE股', total_shares=Decimal('1000'),
            init_net_profit=Decimal('1000'), industry_pe=12, current_carbon=0,
            industry_avg_carbon=0, happiness=0, init_price=Decimal('10'),
            current_price=Decimal('10'), round=0,
            pe_field_refs=[{'companyId': self.company.id, 'fieldId': self.field.id}],
        )
        url = f'{self.base}/stocks/{stock.code}'
        resp = self.client.patch(url, {'peFieldRefs': []}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['peFieldRefs'], [])
        pe = float(resp.json()['industryPe'])
        self.assertGreaterEqual(pe, 0)
        self.assertLessEqual(pe, 20)

    def test_pe_options_endpoint(self):
        resp = self.client.get(f'{self.base}/pe-field-options')
        self.assertEqual(resp.status_code, 200, resp.content)
        items = resp.json()['items']
        self.assertTrue(
            any(item['companyId'] == self.company.id and item['fieldId'] == self.field.id
                and item['value'] == 12.0 for item in items)
        )
