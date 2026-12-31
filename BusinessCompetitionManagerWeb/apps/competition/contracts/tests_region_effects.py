"""区域字段合同落账：校验所属区域 → 写区域值 → 审计/日志 → 回滚。"""

from django.contrib.auth import get_user_model

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.errors import ContractError
from apps.competition.contracts.models import Contract, ContractFieldEffect
from apps.competition.contracts.freeze import freeze_contract
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue
from apps.competition.regions import services as region_services
from apps.competition.regions.models import Region, RegionField, RegionFieldValue
from plugins_runtime.api import Effect
from apps.common.testing import CompetitionTestCase

User = get_user_model()

class RegionFieldEffectTests(CompetitionTestCase):
    competition_name = '区域效果赛'
    competition_code = 'RFE'

    def setUp(self):
        super().setUp()

        self.user = User.objects.create_user(
            username='rfe_admin', password='x' * 12, email='rfe_admin@test.local',
            is_superuser=True)
        self.company = Company.objects.create(name='区域公司')
        CompanyFieldValue.objects.create(
            company=self.company, field_key='location', value='"华东"', version=1)

        self.region = Region.objects.create(name='华东')
        self.field = RegionField.objects.create(
            field_key='market_capacity', name='市场容量',
            field_type=RegionField.FieldType.NUMBER, default_value=100,
            timer_enabled=True,
            timer_trigger=RegionField.TimerTrigger.FY_START,
            timer_op='ADD', timer_value=1,
        )
        RegionFieldValue.objects.create(
            region=self.region, field_key='market_capacity', value=100, version=1)
        self.contract = Contract.objects.create(
            contract_type_key='PO', name='区域合同', status=Contract.Status.PENDING_EXEC,
            parties=[{'role': 'BUYER', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={'quantity': 1}, round_no=1, created_by=self.user.id,
        )

    def tearDown(self):
        ctx.clear_request_context()

    def _apply(self, effects):
        return engine.apply_effects(
            self.contract, effects, source=FieldLog.Source.CONTRACT_POST,
            operator=self.user)

    def test_region_effect_writes_region_value(self):
        self._apply([Effect('BUYER', 'market_capacity', 'ADD', 50, region='华东')])

        self.assertEqual(
            region_services.read_region_value(self.region.id, 'market_capacity'), 150)
        effect = ContractFieldEffect.objects.get(contract=self.contract)
        self.assertEqual(effect.region_id, self.region.id)
        self.assertEqual(effect.company_id, self.company.id)
        self.assertEqual(effect.after_raw, 150)

        log = FieldLog.objects.get(contract=self.contract, field_key='market_capacity')
        self.assertEqual(log.region_id, self.region.id)
        self.assertEqual(log.data_table, 'REGION')
        self.assertEqual(log.after_raw, 150)

    def test_region_effect_blocked_by_other_contract_modification_freeze(self):
        self._apply([
            Effect('BUYER', 'market_capacity', 'ADD', 10, region='华东'),
        ])
        other = Contract.objects.create(
            contract_type_key='PO', name='修改中的其他合同',
            status=Contract.Status.MOD_APPLYING,
            parties=[{'role': 'BUYER', 'companyId': self.company.id,
                      'confirmOrder': 0}],
            inputs={}, round_no=0, created_by=self.user.id)
        freeze_contract(other)

        with self.assertRaises(ContractError):
            self._apply([
                Effect('BUYER', 'market_capacity', 'ADD', 10, region='华东'),
            ])
        self.assertEqual(
            region_services.read_region_value(
                self.region.id, 'market_capacity'), 110)

        with self.assertRaises(ContractError):
            engine.rollback_round(self.contract, operator=self.user)

    def test_company_must_belong_to_region(self):
        """公司「所在区域」≠ 目标区域时，不能修改该区域字段。"""
        CompanyFieldValue.objects.filter(
            company=self.company, field_key='location').update(value='"华南"')
        with self.assertRaises(engine.ContractError):
            self._apply([Effect('BUYER', 'market_capacity', 'ADD', 50, region='华东')])
        self.assertEqual(
            region_services.read_region_value(self.region.id, 'market_capacity'), 100)

    def test_multi_region_location_allowed(self):
        """所在区域支持多值：包含目标区域名即可。"""
        CompanyFieldValue.objects.filter(
            company=self.company, field_key='location').update(value='"华南,华东"')
        self._apply([Effect('BUYER', 'market_capacity', 'ADD', 10, region='华东')])
        self.assertEqual(
            region_services.read_region_value(self.region.id, 'market_capacity'), 110)

    def test_unknown_region_field_blocked(self):
        with self.assertRaises(engine.ContractError):
            self._apply([Effect('BUYER', 'no_such_field', 'ADD', 1, region='华东')])

    def test_rollback_restores_region_value(self):
        self._apply([Effect('BUYER', 'market_capacity', 'ADD', 50, region='华东')])
        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(
            region_services.read_region_value(self.region.id, 'market_capacity'), 100)

class RegionBackfillSyncTests(CompetitionTestCase):
    """补录历史区域字段：目标财年 + 当前进行中财年同步，回滚两处都恢复。"""
    competition_name = '区域补录同步赛'
    competition_code = 'RBS'

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            username='rbs_admin', password='x' * 12,
            email='rbs_admin@test.local', is_superuser=True)
        self.company = Company.objects.create(name='区域补录公司')
        CompanyFieldValue.objects.create(
            company=self.company, field_key='location', value='"华东"', version=1)
        self.region = Region.objects.create(name='华东')
        self.field = RegionField.objects.create(
            field_key='market_capacity', name='市场容量',
            field_type=RegionField.FieldType.NUMBER, default_value=100,
        )
        self.target_year = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.CLOSED)
        self.current_year = FiscalYear.objects.create(
            year=1, status=FiscalYear.Status.OPEN)
        RegionFieldValue.objects.create(
            region=self.region, field_key='market_capacity',
            fiscal_year=self.target_year, value=100, version=1)
        RegionFieldValue.objects.create(
            region=self.region, field_key='market_capacity',
            fiscal_year=self.current_year, value=200, version=1)
        self.contract = Contract.objects.create(
            contract_type_key='PO', name='区域补录合同',
            status=Contract.Status.POSTED,
            parties=[{'role': 'BUYER', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, fiscal_year=self.target_year, round_no=0,
            created_by=self.user.id, is_backfill=True,
        )

    def tearDown(self):
        ctx.clear_request_context()

    def test_closed_sync_year_blocks_termination_without_partial_rollback(self):
        effects = [Effect('BUYER', 'market_capacity', 'ADD', 5, region=self.region.name)]
        bases = engine._backfill_region_sync_bases(self.contract, effects)
        engine.apply_effects(self.contract, effects, source=FieldLog.Source.CONTRACT_POST,
                             operator=self.user)
        engine._backfill_region_sync(self.contract, effects, self.user, bases=bases)
        self.current_year.status = FiscalYear.Status.CLOSED
        self.current_year.save()
        newer = FiscalYear.objects.create(year=2, status=FiscalYear.Status.OPEN)
        RegionFieldValue.objects.create(region=self.region, field_key='market_capacity',
                                        fiscal_year=newer, value=205, version=1)
        with self.assertRaisesRegex(ContractError, '原同步财年已关闭'):
            engine.terminate_contract(self.contract, user=self.user, reason='撤销')
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, Contract.Status.POSTED)
        values = RegionFieldValue.objects.filter(region=self.region, field_key='market_capacity')
        self.assertEqual(list(values.order_by('fiscal_year__year').values_list('value', flat=True)),
                         [105, 205, 205])

    def test_backfill_syncs_target_and_current_year_then_rolls_back(self):
        effects = [Effect('BUYER', 'market_capacity', 'ADD', 5, region='华东')]
        bases = engine._backfill_region_sync_bases(self.contract, effects)
        engine.apply_effects(
            self.contract, effects, source=FieldLog.Source.CONTRACT_POST,
            operator=self.user)
        engine._backfill_region_sync(
            self.contract, effects, self.user, bases=bases)

        self.assertEqual(
            region_services.read_region_value(
                self.region.id, 'market_capacity',
                fiscal_year=self.target_year),
            105,
        )
        self.assertEqual(
            region_services.read_region_value(
                self.region.id, 'market_capacity',
                fiscal_year=self.current_year),
            205,
        )

        engine.rollback_round(self.contract, operator=self.user)
        engine.rollback_backfill_sync(self.contract, operator=self.user)

        self.assertEqual(
            region_services.read_region_value(
                self.region.id, 'market_capacity',
                fiscal_year=self.target_year),
            100,
        )
        self.assertEqual(
            region_services.read_region_value(
                self.region.id, 'market_capacity',
                fiscal_year=self.current_year),
            200,
        )
