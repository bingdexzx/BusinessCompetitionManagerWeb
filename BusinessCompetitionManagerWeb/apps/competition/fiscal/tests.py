"""财年编排：从第 0 财年开始。"""

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYear, FiscalYearBackup
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.regions.models import Region, RegionField, RegionFieldValue
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.messages.models import Message, MessageRecipient
from apps.common.testing import CompetitionTestCase

class FiscalYearSequenceTests(CompetitionTestCase):
    competition_name = '财年序列赛'
    competition_code = 'FY'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='fy_admin', password='x' * 12, email='fy_admin@test.local',
            is_superuser=True)

    def tearDown(self):
        ctx.clear_request_context()

    def test_first_open_excludes_another_connection_before_year_exists(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import connections

        # 当前连接在外层测试事务持锁，另一线程使用独立的 PostgreSQL 连接。
        with fiscal_services.comp_atomic():
            fiscal_services._lock_fiscal_transition()

            def competing_open():
                ctx.set_competition_context(self.cid, self.alias)
                try:
                    fiscal_services.open_fiscal_year(user=self.user)
                finally:
                    connections.close_all()
                    ctx.clear_request_context()

            with ThreadPoolExecutor(max_workers=1) as pool:
                with self.assertRaisesRegex(fiscal_services.FiscalError, '正在开启或结束'):
                    pool.submit(competing_open).result(timeout=10)
            self.assertFalse(FiscalYear.objects.exists())
            self.assertFalse(FiscalFieldSnapshot.objects.exists())
        self.assertEqual(fiscal_services.open_fiscal_year(user=self.user).year, 0)
        self.assertEqual(FiscalYear.objects.count(), 1)

    def test_first_year_is_zero_then_increments(self):
        first = fiscal_services.open_fiscal_year(user=self.user)
        self.assertEqual(first.year, 0)
        fiscal_services.close_fiscal_year(user=self.user)

        second = fiscal_services.open_fiscal_year(user=self.user)
        self.assertEqual(second.year, 1)
        self.assertEqual(
            list(FiscalYear.objects.order_by('year').values_list('year', flat=True)),
            [0, 1],
        )

    def test_pending_contract_warning_does_not_block_close(self):
        from apps.competition.contracts.models import Contract
        from rest_framework.test import APIClient

        year = fiscal_services.open_fiscal_year(user=self.user)
        for extra in ({}, {'deleted_at': timezone.now()}, {'is_backfill': True}):
            Contract.objects.create(fiscal_year=year, contract_type_key='test', created_by=self.user.pk,
                                    status='PENDING_PARTY', **extra)
        client = APIClient(HTTP_HOST='127.0.0.1')
        client.force_authenticate(self.user)
        response = client.get(f'/api/competitions/{self.cid}/fiscal-years')
        self.assertEqual(response.json()[0]['pendingContractCount'], 1)
        ctx.set_competition_context(self.cid, self.competition.db_name)
        fiscal_services.close_fiscal_year(user=self.user)
        year.refresh_from_db()
        self.assertEqual(year.status, 'CLOSED')

    def test_contract_freeze_blocks_open_and_close(self):
        from apps.competition.contracts.models import Contract
        from apps.competition.ledger.models import ContractFreeze

        fy0 = fiscal_services.open_fiscal_year(user=self.user)
        company = Company.objects.create(name='冻结公司')
        contract = Contract.objects.create(
            contract_type_key='PO', name='冻结合同',
            status=Contract.Status.POSTED, parties=[], created_by=self.user.id)
        ContractFreeze.objects.create(
            contract=contract, company=company, field_key='*')

        with self.assertRaises(fiscal_services.FiscalError):
            fiscal_services.close_fiscal_year(user=self.user)
        fy0.refresh_from_db()
        self.assertEqual(fy0.status, FiscalYear.Status.OPEN)

        ContractFreeze.objects.update(unfrozen_at=timezone.now())
        fiscal_services.close_fiscal_year(user=self.user)
        ContractFreeze.objects.create(
            contract=contract, company=company, field_key='*')
        with self.assertRaises(fiscal_services.FiscalError):
            fiscal_services.open_fiscal_year(user=self.user)
        self.assertEqual(FiscalYear.objects.count(), 1)

class FiscalYearNoticeTests(CompetitionTestCase):
    """财年开始/结束给比赛内有效成员发系统通知。"""
    competition_name = '财年通知赛'
    competition_code = 'FYN'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='fy_notice_admin', password='x' * 12,
            email='fy_notice_admin@test.local', is_superuser=True)
        self.member = get_user_model().objects.create_user(
            username='fy_notice_member', password='x' * 12,
            email='fy_notice_member@test.local')
        self.inactive = get_user_model().objects.create_user(
            username='fy_notice_inactive', password='x' * 12,
            email='fy_notice_inactive@test.local')
        CompetitionMembership.objects.create(
            user=self.member, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER, is_active=True)
        CompetitionMembership.objects.create(
            user=self.inactive, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER, is_active=False)

    def tearDown(self):
        ctx.clear_request_context()

    def _notices(self):
        return Message.objects.using('default').filter(
            kind=Message.Kind.SYSTEM, competition_id=self.cid).order_by('id')

    def test_open_and_close_send_member_notices(self):
        fiscal_services.open_fiscal_year(user=self.user)
        notices = list(self._notices())
        self.assertEqual(len(notices), 1)
        self.assertIn('财年 0 开始', notices[0].title)
        self.assertEqual(notices[0].payload.get('event'), 'FY_START')
        self.assertEqual(
            list(MessageRecipient.objects.using('default')
                 .filter(message=notices[0]).values_list('user_id', flat=True)),
            [self.member.id],
        )

        fiscal_services.close_fiscal_year(user=self.user)
        notices = list(self._notices())
        self.assertEqual(len(notices), 2)
        self.assertIn('财年 0 结束', notices[1].title)
        self.assertEqual(notices[1].payload.get('event'), 'FY_END')
        self.assertEqual(
            list(MessageRecipient.objects.using('default')
                 .filter(message=notices[1]).values_list('user_id', flat=True)),
            [self.member.id],
        )

    def test_no_member_no_notice(self):
        self.inactive.is_active = False
        self.member.is_active = False
        self.member.save(update_fields=['is_active'])
        CompetitionMembership.objects.filter(competition=self.competition).update(is_active=False)
        fiscal_services.open_fiscal_year(user=self.user)
        self.assertFalse(self._notices().exists())

class FiscalYearTimerTests(CompetitionTestCase):
    competition_name = '财年定时器赛'
    competition_code = 'FYT'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='fyt_admin', password='x' * 12, email='fyt_admin@test.local',
            is_superuser=True)
        self.company = Company.objects.create(name='定时器公司')

    def tearDown(self):
        ctx.clear_request_context()

    def _field(self, key, field_type='NUMBER', table='ENTITY', **extra):
        values = {
            'field_key': key, 'name': key, 'field_type': field_type,
            'data_table': table, 'timer_enabled': True,
            'timer_trigger': IndustryField.TimerTrigger.FY_START,
        }
        values.update(extra)
        return IndustryField.objects.create(**values)

    def _value(self, key, value, fiscal_year=None):
        return CompanyFieldValue.objects.create(
            company=self.company, field_key=key,
            fiscal_year=fiscal_year, value=value,
            version=1)

    def test_fy_start_set_entity(self):
        self._field('labor', timer_op='SET', timer_value=7)
        fiscal_services.open_fiscal_year(user=self.user)

        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='labor', fiscal_year__isnull=True)
        self.assertEqual(row.value, 7)
        log = FieldLog.objects.get(company=self.company, field_key='labor')
        self.assertEqual(log.source, FieldLog.Source.FY_TIMER)
        self.assertEqual(log.op, 'SET')
        self.assertEqual(log.before_raw, 0.0)
        self.assertEqual(log.after_raw, 7)

    def test_same_key_timers_are_isolated_by_company_industry(self):
        company_a = Company.objects.create(
            name='定时器A', industry_key='industry_a')
        company_b = Company.objects.create(
            name='定时器B', industry_key='industry_b')
        for owner, value in (('industry_a', 7), ('industry_b', 9)):
            IndustryField.objects.create(
                field_key='labor', name=f'{owner}劳动', field_type='NUMBER',
                data_table=IndustryField.DataTable.ENTITY,
                industry_key=owner, plugin_key=owner,
                timer_enabled=True,
                timer_trigger=IndustryField.TimerTrigger.FY_START,
                timer_op='SET', timer_value=value,
            )
        fiscal_services.open_fiscal_year(user=self.user)

        self.assertEqual(CompanyFieldValue.objects.get(
            company=company_a, field_key='labor',
            fiscal_year__isnull=True).value, 7)
        self.assertEqual(CompanyFieldValue.objects.get(
            company=company_b, field_key='labor',
            fiscal_year__isnull=True).value, 9)

    def test_fy_start_add_entity_uses_current_value_and_recalculates_formula(self):
        self._field('base', timer_op='ADD', timer_value=10)
        self._value('base', 100)
        self._field(
            'total', formula='base * 2', is_calculated=True,
            timer_enabled=False, timer_trigger='')
        self._value('total', 200)

        fiscal_services.open_fiscal_year(user=self.user)

        base = CompanyFieldValue.objects.get(
            company=self.company, field_key='base', fiscal_year__isnull=True)
        total = CompanyFieldValue.objects.get(
            company=self.company, field_key='total', fiscal_year__isnull=True)
        self.assertEqual(base.value, 110)
        self.assertEqual(total.value, 220)
        calc_log = FieldLog.objects.get(
            company=self.company, field_key='total',
            source=FieldLog.Source.CALC)
        self.assertEqual(calc_log.before_raw, 200)
        self.assertEqual(calc_log.after_raw, 220)

    def test_fy_start_add_finance_uses_previous_year_value(self):
        self._field(
            'cash', table='FINANCE', default_value=0,
            timer_op='ADD', timer_value=10)
        fy0 = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.CLOSED)
        self._value('cash', 100, fiscal_year=fy0)

        fy1 = fiscal_services.open_fiscal_year(user=self.user)

        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year=fy1)
        self.assertEqual(row.value, 110)
        log = FieldLog.objects.get(
            company=self.company, field_key='cash',
            source=FieldLog.Source.FY_TIMER)
        self.assertEqual(log.op, 'ADD')
        self.assertEqual(log.before_raw, 100)
        self.assertEqual(log.after_raw, 110)

    def test_fy_start_add_finance_falls_back_to_default(self):
        self._field(
            'cash', table='FINANCE', default_value=5,
            timer_op='ADD', timer_value=2)
        fy0 = fiscal_services.open_fiscal_year(user=self.user)

        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year=fy0)
        self.assertEqual(row.value, 7)

    def test_first_fy_migrates_no_year_finance_initial_values(self):
        self._field(
            'cash', table='FINANCE', timer_enabled=False, timer_trigger='')
        self._field(
            'equity', table='FINANCE', timer_enabled=False, timer_trigger='')
        self._value('cash', 100)
        self._value('equity', 40)

        fy0 = fiscal_services.open_fiscal_year(user=self.user)

        cash = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year=fy0)
        equity = CompanyFieldValue.objects.get(
            company=self.company, field_key='equity', fiscal_year=fy0)
        self.assertEqual(cash.value, 100)
        self.assertEqual(equity.value, 40)

    def test_first_fy_timer_uses_migrated_no_year_finance_base(self):
        self._field(
            'cash', table='FINANCE', default_value=0,
            timer_op='ADD', timer_value=10)
        self._value('cash', 100)

        fy0 = fiscal_services.open_fiscal_year(user=self.user)

        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year=fy0)
        self.assertEqual(row.value, 110)

    def test_fy_start_set_from_other_company_field(self):
        self._field('source', timer_enabled=False, timer_trigger='')
        self._value('source', 42)
        self._field(
            'target', timer_op='SET', timer_value_field='source')

        fiscal_services.open_fiscal_year(user=self.user)

        target = CompanyFieldValue.objects.get(
            company=self.company, field_key='target', fiscal_year__isnull=True)
        self.assertEqual(target.value, 42)

    def test_fy_start_finance_reference_uses_previous_year_value(self):
        self._field(
            'cash', table='FINANCE', default_value=0,
            timer_enabled=False, timer_trigger='')
        self._field(
            'target', table='FINANCE', default_value=0,
            timer_op='SET', timer_value_field='cash')
        fy0 = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        self._value('cash', 50, fiscal_year=fy0)

        fy1 = fiscal_services.open_fiscal_year(user=self.user)

        target = CompanyFieldValue.objects.get(
            company=self.company, field_key='target', fiscal_year=fy1)
        self.assertEqual(target.value, 50)

    def test_fy_timers_reference_pre_boundary_values(self):
        self._field('source', timer_op='SET', timer_value=100)
        self._value('source', 10)
        self._field('target', timer_op='ADD', timer_value_field='source')
        self._value('target', 1)

        fiscal_services.open_fiscal_year(user=self.user)

        source = CompanyFieldValue.objects.get(
            company=self.company, field_key='source', fiscal_year__isnull=True)
        target = CompanyFieldValue.objects.get(
            company=self.company, field_key='target', fiscal_year__isnull=True)
        self.assertEqual(source.value, 100)
        self.assertEqual(target.value, 11)

    def test_timer_reference_to_missing_field_is_ignored(self):
        self._field('target', timer_op='SET', timer_value_field='missing')

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertFalse(CompanyFieldValue.objects.filter(
            company=self.company, field_key='target').exists())

    def test_fy_end_sub_finance_runs_before_backup(self):
        self._field(
            'cash', table='FINANCE', default_value=0,
            timer_trigger=IndustryField.TimerTrigger.FY_END,
            timer_op='SUB', timer_value=30)
        fy0 = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.OPEN)
        self._value('cash', 100, fiscal_year=fy0)

        fiscal_services.close_fiscal_year(user=self.user)

        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year=fy0)
        self.assertEqual(row.value, 70)
        backup = FiscalYearBackup.objects.get(
            fiscal_year=fy0, company=self.company)
        self.assertEqual(backup.snapshot.get('cash'), 70)
        log = FieldLog.objects.get(
            company=self.company, field_key='cash',
            source=FieldLog.Source.FY_TIMER)
        self.assertEqual(log.op, 'SUB')
        self.assertEqual(log.before_raw, 100)
        self.assertEqual(log.after_raw, 70)

    def test_dict_timer_add_uses_current_entity_value(self):
        self._field(
            'stock', field_type='DICT', default_value={'a': 1},
            timer_op='ADD', timer_value={'a': 2})
        self._value('stock', {'a': 10})

        fiscal_services.open_fiscal_year(user=self.user)

        row = CompanyFieldValue.objects.get(
            company=self.company, field_key='stock', fiscal_year__isnull=True)
        self.assertEqual(row.value, {'a': 12})

    def test_timer_without_operation_is_ignored(self):
        self._field('legacy', timer_op='', timer_value=None)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertFalse(CompanyFieldValue.objects.filter(
            company=self.company, field_key='legacy').exists())
        self.assertFalse(FieldLog.objects.filter(
            source=FieldLog.Source.FY_TIMER, field_key='legacy').exists())

class FiscalYearRegionTimerTests(CompetitionTestCase):
    competition_name = '区域定时器赛'
    competition_code = 'FYR'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='fyr_admin', password='x' * 12, email='fyr_admin@test.local',
            is_superuser=True)
        self.region = Region.objects.create(name='华东')

    def tearDown(self):
        ctx.clear_request_context()

    def _field(self, key, **extra):
        values = {
            'field_key': key, 'name': key, 'field_type': 'NUMBER',
            'timer_enabled': True,
            'timer_trigger': RegionField.TimerTrigger.FY_START,
        }
        values.update(extra)
        return RegionField.objects.create(**values)

    def test_fy_start_set_applies_to_all_regions_and_logs(self):
        other = Region.objects.create(name='华南')
        self._field(
            'market_capacity', default_value=100,
            timer_op='SET', timer_value=5)

        fiscal_services.open_fiscal_year(user=self.user)

        for region in (self.region, other):
            row = RegionFieldValue.objects.get(
                region=region, field_key='market_capacity')
            self.assertEqual(row.value, 5)
        logs = list(FieldLog.objects.filter(
            source=FieldLog.Source.FY_TIMER, field_key='market_capacity'))
        self.assertEqual({log.region_id for log in logs}, {self.region.id, other.id})
        self.assertTrue(all(log.company_id is None for log in logs))
        self.assertTrue(all(log.data_table == 'REGION' for log in logs))
        self.assertTrue(all(log.op == 'SET' for log in logs))
        self.assertTrue(all(log.before_raw == 100 for log in logs))
        self.assertTrue(all(log.after_raw == 5 for log in logs))

    def test_fy_start_add_uses_current_value_and_recomputes_formula(self):
        self._field('base', default_value=0, timer_op='ADD', timer_value=5)
        self._field(
            'double', default_value=0, formula='base * 2',
            timer_enabled=False, timer_trigger='')
        RegionFieldValue.objects.create(
            region=self.region, field_key='base', value=10, version=1)
        RegionFieldValue.objects.create(
            region=self.region, field_key='double', value=20, version=1)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='base').value, 15)
        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='double').value, 30)
        log = FieldLog.objects.get(
            region=self.region, field_key='base',
            source=FieldLog.Source.FY_TIMER)
        self.assertEqual(log.op, 'ADD')
        self.assertEqual(log.before_raw, 10)
        self.assertEqual(log.after_raw, 15)

    def test_fy_start_add_region_falls_back_to_default(self):
        self._field('metric', default_value=7, timer_op='ADD', timer_value=2)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='metric').value, 9)

    def test_region_timer_references_other_region_field(self):
        self._field('source', default_value=0, timer_enabled=False, timer_trigger='')
        self._field('target', default_value=0, timer_op='SET',
                    timer_value_field='source')
        RegionFieldValue.objects.create(
            region=self.region, field_key='source', value=30, version=1)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='target').value, 30)

    def test_region_timers_reference_pre_boundary_values(self):
        self._field('source', default_value=0, timer_op='SET', timer_value=100)
        self._field('target', default_value=0, timer_op='ADD',
                    timer_value_field='source')
        RegionFieldValue.objects.create(
            region=self.region, field_key='source', value=10, version=1)
        RegionFieldValue.objects.create(
            region=self.region, field_key='target', value=1, version=1)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='source').value, 100)
        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='target').value, 11)

    def test_fy_end_sub_uses_current_region_value(self):
        self._field(
            'market_capacity', default_value=100,
            timer_trigger=RegionField.TimerTrigger.FY_END,
            timer_op='SUB', timer_value=20)
        FiscalYear.objects.create(year=0, status=FiscalYear.Status.OPEN)
        RegionFieldValue.objects.create(
            region=self.region, field_key='market_capacity', value=100, version=1)

        fiscal_services.close_fiscal_year(user=self.user)

        self.assertEqual(RegionFieldValue.objects.get(
            region=self.region, field_key='market_capacity').value, 80)
        log = FieldLog.objects.get(
            region=self.region, field_key='market_capacity',
            source=FieldLog.Source.FY_TIMER)
        self.assertEqual(log.op, 'SUB')
        self.assertEqual(log.before_raw, 100)
        self.assertEqual(log.after_raw, 80)

    def test_region_values_are_separated_by_fiscal_year_and_carry_forward(self):
        from apps.competition.regions.services import (
            read_region_value, write_region_value,
        )

        self._field('metric', default_value=0, timer_enabled=False, timer_trigger='')
        fy0 = fiscal_services.open_fiscal_year(user=self.user)
        write_region_value(self.region.id, 'metric', 10, fiscal_year=fy0)
        self.assertEqual(read_region_value(
            self.region.id, 'metric', fiscal_year=fy0), 10)

        fiscal_services.close_fiscal_year(user=self.user)
        fy1 = fiscal_services.open_fiscal_year(user=self.user)
        write_region_value(self.region.id, 'metric', 20, fiscal_year=fy1)

        self.assertEqual(read_region_value(
            self.region.id, 'metric', fiscal_year=fy0), 10)
        self.assertEqual(read_region_value(
            self.region.id, 'metric', fiscal_year=fy1), 20)

    def test_region_timer_without_operation_is_ignored(self):
        self._field('legacy', timer_op='', timer_value=None)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertFalse(RegionFieldValue.objects.filter(
            field_key='legacy').exists())
        self.assertFalse(FieldLog.objects.filter(
            source=FieldLog.Source.FY_TIMER, field_key='legacy').exists())

    def test_region_formula_timer_conflict_is_ignored(self):
        self._field(
            'derived', formula='base * 2', default_value=0,
            timer_op='SET', timer_value=9)

        fiscal_services.open_fiscal_year(user=self.user)

        self.assertFalse(RegionFieldValue.objects.filter(field_key='derived').exists())

class FiscalFieldSnapshotTests(CompetitionTestCase):
    """财年开始/结束时记录公司字段和区域字段的全量快照。"""
    competition_name = '财年字段快照赛'
    competition_code = 'FYFS'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='fyfs_admin', password='x' * 12, email='fyfs_admin@test.local',
            is_superuser=True)
        self.company = Company.objects.create(name='快照公司')
        self.region = Region.objects.create(name='华东')

    def tearDown(self):
        ctx.clear_request_context()

    def _company_field(self, key, table='ENTITY', **extra):
        values = {
            'field_key': key, 'name': key, 'field_type': 'NUMBER',
            'data_table': table,
        }
        values.update(extra)
        return IndustryField.objects.create(**values)

    def _region_field(self, key, **extra):
        values = {
            'field_key': key, 'name': key, 'field_type': 'NUMBER',
        }
        values.update(extra)
        return RegionField.objects.create(**values)

    def test_open_snapshot_contains_all_company_and_region_fields(self):
        self._company_field('labor')
        CompanyFieldValue.objects.create(
            company=self.company, field_key='labor', value=7, version=1)
        self._company_field('cash', table='FINANCE')
        prior = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', fiscal_year=prior,
            value=100, version=1)
        self._company_field('equity', table='FINANCE')
        self._region_field('population')
        RegionFieldValue.objects.create(
            region=self.region, field_key='population', value=20, version=1)

        fy = fiscal_services.open_fiscal_year(user=self.user)

        company_rows = {
            row.field_key: row.value
            for row in FiscalFieldSnapshot.objects.filter(
                fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.OPEN,
                scope=FiscalFieldSnapshot.Scope.COMPANY, company=self.company)
        }
        self.assertEqual(company_rows, {
            'labor': 7,
            # 新财年还没有显式行时，财务字段沿用最近一个财年的值。
            'cash': 100,
            # 所有已定义字段都落快照，未赋值的数值字段记 0。
            'equity': 0.0,
        })
        region_rows = {
            row.field_key: row.value
            for row in FiscalFieldSnapshot.objects.filter(
                fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.OPEN,
                scope=FiscalFieldSnapshot.Scope.REGION, region=self.region)
        }
        self.assertEqual(region_rows, {'population': 20})

    def test_close_snapshot_runs_after_fy_end_timers(self):
        self._company_field(
            'cash', table='FINANCE',
            timer_enabled=True,
            timer_trigger=IndustryField.TimerTrigger.FY_END,
            timer_op='SUB', timer_value=30)
        self._region_field(
            'market_capacity',
            timer_enabled=True,
            timer_trigger=RegionField.TimerTrigger.FY_END,
            timer_op='SUB', timer_value=20)
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.OPEN)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', fiscal_year=fy,
            value=100, version=1)
        RegionFieldValue.objects.create(
            region=self.region, field_key='market_capacity', value=100, version=1)

        fiscal_services.close_fiscal_year(user=self.user)

        company = FiscalFieldSnapshot.objects.get(
            fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.CLOSE,
            scope=FiscalFieldSnapshot.Scope.COMPANY,
            company=self.company, field_key='cash')
        self.assertEqual(company.value, 70)
        region = FiscalFieldSnapshot.objects.get(
            fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.CLOSE,
            scope=FiscalFieldSnapshot.Scope.REGION,
            region=self.region, field_key='market_capacity')
        self.assertEqual(region.value, 80)

    def test_snapshot_is_idempotent_for_the_same_stage(self):
        self._company_field('labor')
        CompanyFieldValue.objects.create(
            company=self.company, field_key='labor', value=7, version=1)
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.OPEN)

        first = fiscal_services._snapshot_all_fields(
            fy, stage=FiscalFieldSnapshot.Stage.OPEN)
        second = fiscal_services._snapshot_all_fields(
            fy, stage=FiscalFieldSnapshot.Stage.OPEN)

        self.assertEqual(first, second)
        self.assertEqual(
            FiscalFieldSnapshot.objects.filter(
                fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.OPEN).count(),
            first,
        )
