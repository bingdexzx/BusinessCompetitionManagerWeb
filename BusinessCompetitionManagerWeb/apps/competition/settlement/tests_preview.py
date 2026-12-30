"""结算试算与报告导出：试算不落库、报告导出 xlsx。"""

from io import BytesIO

from django.contrib.auth import get_user_model
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue
from apps.competition.settlement.services import preview_settlement
from apps.competition.settlement.models import ScoringCriterion, SettlementRun
from apps.global_.memberships.models import CompetitionMembership
from apps.common.testing import CompetitionTestCase

ALIAS = 'comp_unittest'

User = get_user_model()
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

class SettlementPreviewTests(CompetitionTestCase):
    competition_name = '试算测试赛'
    competition_code = 'SP'

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user(
            username='sp_admin', password='x' * 12, email='sp_admin@test.local',
            is_superuser=True)
        self.player = User.objects.create_user(
            username='sp_player', password='x' * 12, email='sp_player@test.local')
        CompetitionMembership.objects.create(
            user=self.player, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)

        for name, revenue in (('甲公司', 100), ('乙公司', 200)):
            company = Company.objects.create(name=name)
            CompanyFieldValue.objects.create(
                company=company, field_key='revenue', fiscal_year=None,
                value=revenue, version=1)
        ScoringCriterion.objects.create(
            name='营收', field_key='revenue', aggregation='SUM',
            direction='HIGHER_BETTER', weight=1.0, enabled=True)

        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_preview_query_count_and_annual_aggregation(self):
        with self.assertNumQueries(3, using=ALIAS):
            preview_settlement()

        Company.objects.bulk_create([Company(name=f'公司{i}') for i in range(98)])
        companies = list(Company.objects.order_by('id'))
        years = [FiscalYear.objects.create(year=i) for i in range(3)]
        fields = ['revenue'] + [f'field{i}' for i in range(1, 10)]
        ScoringCriterion.objects.bulk_create([
            ScoringCriterion(name=key, field_key=key,
                             aggregation=['SUM', 'LATEST', 'AVERAGE'][i % 3])
            for i, key in enumerate(fields[1:], 1)
        ])
        CompanyFieldValue.objects.bulk_create([
            CompanyFieldValue(company=company, field_key=key, fiscal_year=year,
                              value=i + year.year)
            for i, company in enumerate(companies) for key in fields for year in years
        ])
        # 100 家公司、10 项指标、3 个财年，仍只查准则、公司和字段各一次。
        with self.assertNumQueries(3, using=ALIAS):
            result = preview_settlement()
        first, last = result['entries'][0], result['entries'][-1]
        self.assertEqual((first['rank'], first['score']), (1, 1000))
        self.assertEqual((last['rank'], last['score']), (100, 0))
        # 原有实体值不应参与存在财年数据的指标。
        self.assertEqual([d['value'] for d in last['detail'].values()][:3], [3, 2, 1])

    def test_preview_does_not_persist(self):
        response = self.client.post(
            f'/api/competitions/{self.cid}/settlement/preview', {},
            format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body['preview'])
        self.assertEqual(len(body['entries']), 2)
        self.assertEqual(body['entries'][0]['companyName'], '乙公司')
        self.assertEqual(body['entries'][0]['rank'], 1)
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertEqual(SettlementRun.objects.count(), 0)

    def test_player_cannot_preview(self):
        client = APIClient()
        client.force_authenticate(self.player)
        response = client.post(
            f'/api/competitions/{self.cid}/settlement/preview', {},
            format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 403)

    def test_export_requires_existing_run(self):
        response = self.client.get(
            f'/api/competitions/{self.cid}/settlement/export', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 400)

    def test_export_returns_xlsx_after_run(self):
        run_response = self.client.post(
            f'/api/competitions/{self.cid}/settlement/run', {},
            format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(run_response.status_code, 201, run_response.content)

        response = self.client.get(
            f'/api/competitions/{self.cid}/settlement/export', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertEqual(response['Content-Type'], XLSX)
        sheet = load_workbook(BytesIO(response.content)).active
        headers = [cell.value for cell in sheet[1]]
        self.assertIn('名次', headers)
        self.assertIn('总分', headers)
        rows = list(sheet.iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0], 1)
        self.assertEqual(rows[0][1], '乙公司')

    def _post(self, action, **data):
        return self.client.post(f'/api/competitions/{self.cid}/settlement/{action}',
                                data, format='json', HTTP_HOST='127.0.0.1')

    def test_weight_validation(self):
        data = {'name': '成本', 'fieldKey': 'cost'}
        for value in (0, '0', 1):
            response = self._post('config', **data, **({} if value == 1 else {'weight': value}))
            self.assertEqual(response.status_code, 201)
            ctx.set_competition_context(self.cid, ALIAS)
            self.assertEqual(ScoringCriterion.objects.get(pk=response.json()['id']).weight, float(value))
        for value in (-1, 'NaN', 'Infinity', None, True):
            self.assertEqual(self._post('config', **data, weight=value).status_code, 400)

    def test_no_effective_rules_and_missing_values(self):
        ScoringCriterion.objects.update(weight=0)
        for action in ('preview', 'run'):
            self.assertEqual(self._post(action).status_code, 400)
        ctx.set_competition_context(self.cid, ALIAS)
        ScoringCriterion.objects.update(weight=1, direction='LOWER_BETTER')
        CompanyFieldValue.objects.filter(value=100).delete()
        for action in ('preview', 'run'):
            response = self._post(action)
            self.assertEqual(response.status_code, 400)
            self.assertIn('revenue', str(response.data))
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertFalse(SettlementRun.objects.exists())

    def test_duplicate_names_and_zero_weight(self):
        ScoringCriterion.objects.create(name='营收', field_key='revenue', weight=2)
        ScoringCriterion.objects.create(name='未填', field_key='missing', weight=0)
        first = self._post('preview').json()['entries'][0]
        self.assertEqual(first['score'], 300)
        self.assertEqual([v['score'] for v in first['detail'].values()], [100, 200])
        self.assertEqual(self._post('run').status_code, 201)
        base = f'/api/competitions/{self.cid}/settlement/'
        result = self.client.get(base + 'result', HTTP_HOST='127.0.0.1').json()
        self.assertEqual(result['entries'][0], first)
        report = self.client.get(base + 'export', HTTP_HOST='127.0.0.1')
        sheet = load_workbook(BytesIO(report.content)).active
        self.assertEqual([cell.value for cell in sheet[2]][2:], [300, 100, 200])

    def test_legacy_result_does_not_repeat_overwritten_detail(self):
        criteria = [{'id': i, 'name': name, 'weight': 1}
                    for i, name in enumerate(['成本', '成本', '营收'])]
        SettlementRun.objects.create(status='SUCCESS', criteria_snapshot=criteria, result={
            'entries': [{'detail': {'成本': {'score': 10}, '营收': {'score': 20}}}]})
        response = self.client.get(f'/api/competitions/{self.cid}/settlement/result',
                                   HTTP_HOST='127.0.0.1').json()
        self.assertTrue(response['incompleteDetail'])
        self.assertEqual(response['entries'][0]['detail'], {'营收': {'score': 20}})
