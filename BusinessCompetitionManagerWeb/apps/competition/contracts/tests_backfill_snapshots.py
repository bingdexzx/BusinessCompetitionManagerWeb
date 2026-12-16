"""补录后刷新字段快照：目标财年 CLOSE 快照随补录执行/回滚更新。"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYearBackup
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.industries.services import recompute_company_fields
from apps.competition.regions.models import Region, RegionField, RegionFieldValue
from apps.competition.regions.services import recompute_region_formulas
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db
from plugins_runtime.api import Effect

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class _SnapshotBackfillModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = []

    @staticmethod
    def check(contract_ctx):
        return []

    @staticmethod
    def apply(contract_ctx):
        return [
            Effect('buyer', 'cash', 'SUB', 100),
            Effect('buyer', 'stock', 'ADD', 5),
            Effect('buyer', 'population', 'ADD', 5, region='华东'),
        ]


class BackfillSnapshotRefreshTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='补录快照赛', code='BFS', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.user = get_user_model().objects.create_user(
            username='bfs_admin', password='x' * 12, email='bfs_admin@test.local',
            is_superuser=True)
        self.region = Region.objects.create(name='华东')
        self.company = Company.objects.create(name='快照公司', region=self.region)
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type='NUMBER',
            data_table=IndustryField.DataTable.FINANCE)
        IndustryField.objects.create(
            field_key='stock', name='库存', field_type='NUMBER',
            data_table=IndustryField.DataTable.ENTITY)
        IndustryField.objects.create(
            field_key='other', name='其他', field_type='NUMBER',
            data_table=IndustryField.DataTable.ENTITY)
        IndustryField.objects.create(
            field_key='cash_limit', name='现金额度', field_type='NUMBER',
            data_table=IndustryField.DataTable.FINANCE,
            formula='cash * 0.5', is_calculated=True)
        IndustryField.objects.create(
            field_key='stock_ratio', name='库存指标', field_type='NUMBER',
            data_table=IndustryField.DataTable.ENTITY,
            formula='stock * 2', is_calculated=True)
        RegionField.objects.create(
            field_key='population', name='人口', field_type='NUMBER')
        RegionField.objects.create(
            field_key='population_bonus', name='人口加成', field_type='NUMBER',
            formula='population * 2')

        # 走真实的开/关财年流程生成 OPEN/CLOSE 快照与财年末备份。
        self.fy0 = fiscal_services.open_fiscal_year(user=self.user)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash',
            fiscal_year=self.fy0, value=1000, version=1)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='stock', value=10, version=1)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='other', value=42, version=1)
        RegionFieldValue.objects.create(
            region=self.region, field_key='population', value=100, version=1)
        recompute_company_fields(
            self.company, fiscal_year=self.fy0, operator=self.user)
        recompute_region_formulas(self.region.id)
        fiscal_services.close_fiscal_year(user=self.user)

        self._orig_load = engine.load_contract_module
        engine.load_contract_module = lambda contract: _SnapshotBackfillModule

    def tearDown(self):
        engine.load_contract_module = self._orig_load
        ctx.clear_request_context()

    def _snapshot(self, *, field_key, company=False, region=False, stage='CLOSE'):
        filters = {
            'fiscal_year': self.fy0,
            'stage': stage,
            'scope': ('COMPANY' if company else 'REGION'),
            'field_key': field_key,
        }
        if company:
            filters['company'] = self.company
        else:
            filters['region'] = self.region
        return FiscalFieldSnapshot.objects.get(**filters)

    def _create_backfill(self):
        return Contract.objects.create(
            name='补录快照测试', contract_type_key='snapshot_backfill',
            status=Contract.Status.BACKFILL_REVIEW,
            parties=[{'role': 'buyer', 'companyId': self.company.id}],
            inputs={}, fiscal_year=self.fy0, created_by=self.user.id,
            is_backfill=True,
        )

    def _post(self, contract):
        engine.review_backfill(contract, user=self.user, approve=True)
        engine.submit_contract(contract, user=self.user)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.PENDING_PARTY)
        engine.confirm_party(contract, user=self.user)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.POSTED)

    def test_backfill_refreshes_only_affected_close_snapshot_fields(self):
        self.assertEqual(self._snapshot(field_key='cash', company=True).value, 1000)
        self.assertEqual(self._snapshot(field_key='stock', company=True).value, 10)
        self.assertEqual(self._snapshot(field_key='population').value, 100)
        self.assertEqual(
            self._snapshot(field_key='cash_limit', company=True).value, 500)
        self.assertEqual(
            self._snapshot(field_key='stock_ratio', company=True).value, 20)
        self.assertEqual(
            self._snapshot(field_key='population_bonus').value, 200)
        backup = FiscalYearBackup.objects.get(
            fiscal_year=self.fy0, company=self.company).snapshot
        # 财年末备份原来应同时包含实体信息表与财务报表字段。
        self.assertEqual(backup.get('cash'), 1000)
        self.assertEqual(backup.get('stock'), 10)
        self.assertEqual(backup.get('other'), 42)
        # OPEN 快照是财年开始时的状态，不应被后续补录改动。
        self.assertEqual(
            self._snapshot(field_key='cash', company=True, stage='OPEN').value, 0)

        contract = self._create_backfill()
        self._post(contract)

        self.assertEqual(self._snapshot(field_key='cash', company=True).value, 900)
        self.assertEqual(self._snapshot(field_key='stock', company=True).value, 15)
        self.assertEqual(self._snapshot(field_key='population').value, 105)
        self.assertEqual(self._snapshot(field_key='other', company=True).value, 42)
        # 补录后按目标财年重算公司公式字段，并刷新对应快照。
        self.assertEqual(
            self._snapshot(field_key='cash_limit', company=True).value, 450)
        self.assertEqual(
            self._snapshot(field_key='stock_ratio', company=True).value, 30)
        self.assertEqual(
            self._snapshot(field_key='population_bonus').value, 210)
        self.assertEqual(
            self._snapshot(field_key='cash', company=True, stage='OPEN').value, 0)
        self.assertEqual(
            FiscalYearBackup.objects.get(
                fiscal_year=self.fy0, company=self.company).snapshot.get('cash'),
            1000,
        )

    def test_backfill_termination_restores_snapshot_values(self):
        contract = self._create_backfill()
        self._post(contract)

        engine.terminate_contract(contract, user=self.user, reason='快照回滚测试')
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.CANCELLED)

        self.assertEqual(self._snapshot(field_key='cash', company=True).value, 1000)
        self.assertEqual(self._snapshot(field_key='stock', company=True).value, 10)
        self.assertEqual(self._snapshot(field_key='population').value, 100)
        self.assertEqual(self._snapshot(field_key='other', company=True).value, 42)
        self.assertEqual(
            self._snapshot(field_key='cash_limit', company=True).value, 500)
        self.assertEqual(
            self._snapshot(field_key='stock_ratio', company=True).value, 20)
        self.assertEqual(
            self._snapshot(field_key='population_bonus').value, 200)
