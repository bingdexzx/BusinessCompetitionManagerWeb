"""手工改字段：禁改公式字段、按类型与 min/max 校验、version 做真正的 CAS。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fiscal.models import (
    FiscalFieldSnapshot, FiscalYear, FiscalYearBackup,
)
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)

User = get_user_model()


class FieldUpdateGuardTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='字段校验赛', code='FGUARD', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.company = Company.objects.create(name='字段公司')
        self.user = User.objects.create_user(
            username='fguard', password='x' * 12, email='fguard@test.local',
            is_superuser=True)
        CompetitionMembership.objects.create(
            user=self.user, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[self.company.id])
        self.client = APIClient()
        self.client.force_authenticate(self.user)

        IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY, meta={'min': 0, 'max': 1000})
        IndustryField.objects.create(
            field_key='capacity', name='产能', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY)
        IndustryField.objects.create(
            field_key='loan_limit', name='贷款额度', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.FINANCE,
            formula='cash * 0.5', is_calculated=True)
        IndustryField.objects.create(
            field_key='bank_balance', name='银行存款',
            field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.FINANCE)

    def _patch(self, **payload):
        return self.client.patch(
            f'/api/competitions/{self.cid}/companies/{self.company.id}/fields',
            payload, format='json', HTTP_HOST='127.0.0.1')

    def test_calculated_field_cannot_be_edited(self):
        response = self._patch(fieldKey='loan_limit', value=100)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('公式', response.json()['message'])

    def test_unknown_field_rejected(self):
        response = self._patch(fieldKey='nope', value=1)
        self.assertEqual(response.status_code, 400)

    def test_number_type_and_range_validated(self):
        self.assertEqual(self._patch(fieldKey='cash', value='abc').status_code, 400)
        self.assertEqual(self._patch(fieldKey='cash', value=-5).status_code, 400)
        self.assertEqual(self._patch(fieldKey='cash', value=5000).status_code, 400)
        self.assertEqual(self._patch(fieldKey='cash', value=500).status_code, 200)

    def test_version_cas_conflict(self):
        ctx.set_competition_context(self.cid, ALIAS)
        first = self._patch(fieldKey='cash', value=100)
        self.assertEqual(first.status_code, 200, first.content)
        version = first.json()['version']

        stale = self._patch(fieldKey='cash', value=200, expectedVersion=version - 1)
        self.assertEqual(stale.status_code, 409, stale.content)

        fresh = self._patch(fieldKey='cash', value=200, expectedVersion=version)
        self.assertEqual(fresh.status_code, 200, fresh.content)
        ctx.set_competition_context(self.cid, ALIAS)
        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year__isnull=True)
        self.assertEqual(float(row.value), 200.0)
        self.assertEqual(row.version, version + 1)

    def test_entity_edit_recomputes_finance_formula_for_open_year(self):
        open_year = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.OPEN)
        response = self._patch(fieldKey='cash', value=100)
        self.assertEqual(response.status_code, 200, response.content)
        ctx.set_competition_context(self.cid, ALIAS)
        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='loan_limit', fiscal_year=open_year)
        self.assertEqual(float(row.value), 50.0)
        self.assertFalse(CompanyFieldValue.objects.filter(
            company=self.company, field_key='loan_limit',
            fiscal_year__isnull=True).exists())

    def test_table_exposes_versions_for_cas(self):
        self._patch(fieldKey='capacity', value=7)
        response = self.client.get(
            f'/api/competitions/{self.cid}/companies/{self.company.id}/tables/entity',
            HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content)
        fields = {f['key']: f for f in response.json()['fields']}
        self.assertIn('versions', fields['capacity'])
        versions = fields['capacity']['versions']
        # 实体字段无财年：JSON 键会变成字符串 "null"
        self.assertEqual(len(versions), 1, versions)
        self.assertEqual(list(versions.values())[0], 1)
        self.assertIsNone(fields['capacity']['min'])

    def test_company_table_shows_own_industry_fields_only(self):
        self.company.industry_key = 'manufacturer'
        self.company.save(update_fields=['industry_key'])
        IndustryField.objects.create(
            field_key='cash', name='零售现金', field_type='NUMBER',
            industry_key='retail', industry_keys=['retail'],
            plugin_key='retail')
        IndustryField.objects.create(
            field_key='manufacturer_output', name='制造业产量', field_type='NUMBER',
            industry_key='manufacturer', industry_keys=['manufacturer'],
            plugin_key='manufacturer')
        IndustryField.objects.create(
            field_key='retail_only', name='零售专属', field_type='NUMBER',
            industry_key='retail', industry_keys=['retail'],
            plugin_key='retail')

        response = self.client.get(
            f'/api/competitions/{self.cid}/companies/{self.company.id}/tables/entity',
            HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content)
        rows = {field['key']: field for field in response.json()['fields']}
        keys = set(rows)
        self.assertIn('manufacturer_output', keys)
        self.assertIn('cash', keys)  # 旧字段无归属，按兼容口径保留
        self.assertEqual(rows['cash']['name'], '现金')
        self.assertNotIn('retail_only', keys)

        response = self.client.get(
            f'/api/competitions/{self.cid}/companies/{self.company.id}/industry-fields',
            HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content)
        keys = {field['key'] for field in response.json()}
        self.assertIn('manufacturer_output', keys)
        self.assertNotIn('retail_only', keys)

    def test_entity_field_rejects_fiscal_year(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.OPEN)
        response = self._patch(fieldKey='cash', value=100, fiscalYearId=fy.id)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('实体', response.json()['message'])

    def test_finance_field_defaults_to_open_fiscal_year(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.OPEN)
        response = self._patch(fieldKey='bank_balance', value=300)
        self.assertEqual(response.status_code, 200, response.content)
        ctx.set_competition_context(self.cid, ALIAS)
        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='bank_balance', fiscal_year=fy)
        self.assertEqual(float(row.value), 300.0)
        self.assertFalse(CompanyFieldValue.objects.filter(
            company=self.company, field_key='bank_balance',
            fiscal_year__isnull=True).exists())

    def test_finance_field_rejects_unknown_and_missing_fiscal_year(self):
        response = self._patch(
            fieldKey='bank_balance', value=300, fiscalYearId=999999)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('财年不存在', response.json()['message'])
        response = self._patch(fieldKey='bank_balance', value=300)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('开启财年', response.json()['message'])

    def test_manual_finance_edit_refreshes_closed_snapshot(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        ctx.set_competition_context(self.cid, ALIAS)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='bank_balance', fiscal_year=fy,
            value=100, version=1)
        snapshot = FiscalFieldSnapshot.objects.create(
            fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.CLOSE,
            scope=FiscalFieldSnapshot.Scope.COMPANY,
            company=self.company, field_key='bank_balance', value=100)
        backup = FiscalYearBackup.objects.create(
            fiscal_year=fy, company=self.company,
            snapshot={'bank_balance': 100})
        response = self._patch(
            fieldKey='bank_balance', value=200, fiscalYearId=fy.id)
        self.assertEqual(response.status_code, 200, response.content)
        ctx.set_competition_context(self.cid, ALIAS)
        snapshot.refresh_from_db()
        backup.refresh_from_db()
        self.assertEqual(float(snapshot.value), 200.0)
        self.assertEqual(backup.snapshot['bank_balance'], 200.0)

    def test_manual_field_edit_is_transactional(self):
        from unittest import mock

        ctx.set_competition_context(self.cid, ALIAS)
        with mock.patch(
                'apps.competition.industries.services.recompute_company_fields',
                side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self._patch(fieldKey='cash', value=100)
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertFalse(CompanyFieldValue.objects.filter(
            company=self.company, field_key='cash').exists())
        self.assertFalse(FieldLog.objects.filter(
            company=self.company, field_key='cash').exists())

    def test_manual_entity_edit_keeps_history_snapshot_unchanged(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        snapshot = FiscalFieldSnapshot.objects.create(
            fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.CLOSE,
            scope=FiscalFieldSnapshot.Scope.COMPANY,
            company=self.company, field_key='cash', value=10)
        response = self._patch(fieldKey='cash', value=500)
        self.assertEqual(response.status_code, 200, response.content)
        ctx.set_competition_context(self.cid, ALIAS)
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.value, 10)
