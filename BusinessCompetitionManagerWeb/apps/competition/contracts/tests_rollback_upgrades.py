"""回滚升级：定义快照、补录同步追踪、已关闭财年备份、幂等与字段变更链。"""

from django.contrib.auth import get_user_model

from apps.common.testing import CompetitionTestCase
from apps.competition.companies.models import Company
from apps.competition.companies.views import _apply_manual_field_change
from apps.competition.contracts import engine
from apps.competition.contracts.errors import ContractError
from apps.competition.contracts.models import (
    Contract, ContractBackfillSync, ContractModRequest, ContractRollback,
)
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fiscal.models import (
    FiscalFieldSnapshot, FiscalYear, FiscalYearBackup,
)
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from plugins_runtime.api import Effect

User = get_user_model()


class RollbackUpgradeTests(CompetitionTestCase):
    competition_name = '回滚升级赛'
    competition_code = 'RUP'

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            username='rup_user', password='x' * 12,
            email='rup@test.local', is_superuser=True)
        self.company = Company.objects.create(name='回滚公司')

    def _field(self, key='cash', **extra):
        values = {
            'field_key': key, 'name': key,
            'field_type': IndustryField.FieldType.NUMBER,
            'data_table': IndustryField.DataTable.ENTITY,
        }
        values.update(extra)
        return IndustryField.objects.create(**values)

    def _value(self, key='cash', fiscal_year=None):
        return CompanyFieldValue.objects.get(
            company=self.company, field_key=key, fiscal_year=fiscal_year)

    def _contract(self, *, fy=None, is_backfill=False, round_no=0):
        return Contract.objects.create(
            contract_type_key='PO', name='回滚测试合同',
            status=Contract.Status.POSTED,
            parties=[{'role': 'buyer', 'companyId': self.company.id,
                      'confirmOrder': 0}],
            inputs={}, round_no=round_no, fiscal_year=fy,
            is_backfill=is_backfill, created_by=self.user.id,
        )

    def test_definition_snapshot_keeps_backfill_timer_skip(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        field = self._field(
            data_table=IndustryField.DataTable.ENTITY,
            timer_enabled=True, timer_trigger=IndustryField.TimerTrigger.FY_START,
            timer_op='ADD', timer_value=1,
        )
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract(fy=fy, is_backfill=True)
        rows = engine.apply_effects(
            contract, [Effect.add('buyer', 'cash', 10)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user,
            basis={self.company.id: {'cash': 100}},
        )
        self.assertTrue(rows[0].definition_snapshot.get('timer_enabled'))
        self.assertEqual(self._value().value, 100)  # 定时器实体字段不写当前值

        field.timer_enabled = False
        field.save(update_fields=['timer_enabled'])
        engine.rollback_round(contract, operator=self.user)

        # 即使当前定义已关闭定时器，仍按落账快照跳过回滚写当前值。
        self.assertEqual(self._value().value, 100)

    def test_closed_fiscal_year_rollback_refreshes_snapshot_and_backup(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        self._field(data_table=IndustryField.DataTable.FINANCE)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', fiscal_year=fy,
            value=100, version=1)
        contract = self._contract(fy=fy)
        engine.apply_effects(
            contract, [Effect.add('buyer', 'cash', 10)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        self.assertEqual(self._value(fiscal_year=fy).value, 110)
        snapshot = FiscalFieldSnapshot.objects.create(
            fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.CLOSE,
            scope=FiscalFieldSnapshot.Scope.COMPANY,
            company=self.company, field_key='cash', value=110)
        backup = FiscalYearBackup.objects.create(
            fiscal_year=fy, company=self.company, snapshot={'cash': 110})

        engine.rollback_round(contract, operator=self.user)

        self.assertEqual(self._value(fiscal_year=fy).value, 100)
        snapshot.refresh_from_db()
        backup.refresh_from_db()
        self.assertEqual(snapshot.value, 100)
        self.assertEqual(backup.snapshot['cash'], 100)

    def test_closed_fiscal_year_snapshot_refresh_uses_definition_snapshot(self):
        fy = FiscalYear.objects.create(year=0, status=FiscalYear.Status.CLOSED)
        field = self._field(data_table=IndustryField.DataTable.FINANCE)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', fiscal_year=fy,
            value=100, version=1)
        contract = self._contract(fy=fy)
        engine.apply_effects(
            contract, [Effect.add('buyer', 'cash', 10)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        snapshot = FiscalFieldSnapshot.objects.create(
            fiscal_year=fy, stage=FiscalFieldSnapshot.Stage.CLOSE,
            scope=FiscalFieldSnapshot.Scope.COMPANY,
            company=self.company, field_key='cash', value=110)

        field.data_table = IndustryField.DataTable.ENTITY
        field.save(update_fields=['data_table'])
        engine.rollback_round(contract, operator=self.user)

        snapshot.refresh_from_db()
        self.assertEqual(snapshot.value, 100)
        self.assertEqual(self._value(fiscal_year=fy).value, 100)

    def test_tracked_backfill_sync_missing_record_raises(self):
        target_fy = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.CLOSED)
        self._field(data_table=IndustryField.DataTable.FINANCE)
        contract = self._contract(fy=target_fy, is_backfill=True)
        effects = [Effect.add('buyer', 'cash', 10)]
        rows = engine.apply_effects(
            contract, effects, source=FieldLog.Source.CONTRACT_POST,
            operator=self.user,
            basis={self.company.id: {'cash': 100}},
        )
        engine._backfill_sync(
            contract, effects, self.user, bases={(self.company.id, 'cash'): 100},
            effect_rows=rows,
        )
        contract.refresh_from_db()
        self.assertTrue(contract.backfill_sync_tracked)
        self.assertEqual(ContractBackfillSync.objects.count(), 1)
        ContractBackfillSync.objects.all().delete()

        with self.assertRaises(ContractError):
            engine.rollback_backfill_sync(contract, operator=self.user)

    def test_rollback_is_idempotent_per_round(self):
        self._field()
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract()
        engine.apply_effects(
            contract, [Effect.set('buyer', 'cash', 80)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        engine.rollback_round(contract, operator=self.user)
        self.assertEqual(self._value().value, 100)
        self.assertTrue(ContractRollback.objects.filter(
            contract=contract, round_no=0,
            scope=ContractRollback.Scope.ROUND).exists())
        with self.assertRaises(ContractError):
            engine.rollback_round(contract, operator=self.user)

    def test_terminate_cancels_pending_modification_request(self):
        contract = Contract.objects.create(
            contract_type_key='PO', name='修改中合同',
            status=Contract.Status.MOD_APPLYING,
            parties=[{'role': 'buyer', 'companyId': self.company.id,
                      'confirmOrder': 0}],
            inputs={}, round_no=0, created_by=self.user.id)
        mod = ContractModRequest.objects.create(
            contract=contract, requested_by=self.user.id,
            requested_by_username=self.user.username,
            reason='测试修改', status=ContractModRequest.Status.APPLYING)

        preview = engine.termination_preview(contract, self.user)
        engine.terminate_contract(contract, user=self.user, reason='取消',
                                  impact_version=preview['impactVersion'])

        contract.refresh_from_db()
        mod.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.CANCELLED)
        self.assertEqual(mod.status, ContractModRequest.Status.CANCELLED)

    def test_legacy_set_preview_and_following_reversals(self):
        from apps.competition.fieldlogs.models import FieldChange
        from apps.competition.management.commands.audit_contract_balances import inspect_balances

        self._field()
        CompanyFieldValue.objects.create(company=self.company, field_key='cash', value=100, version=1)
        first, second = self._contract(), self._contract()
        engine.apply_effects(first, [Effect.set('buyer', 'cash', 80)],
                             source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        FieldChange.objects.filter(contract=first).delete()  # 模拟升级前只有效果的合同
        self.assertEqual(next(inspect_balances())['contractId'], first.pk)
        engine.apply_effects(second, [Effect.add('buyer', 'cash', 20)],
                             source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        preview = engine.termination_preview(first, self.user)
        self.assertEqual(preview['changes'][0]['after'], 120)
        self.assertEqual(self._value().value, 100)
        engine.terminate_contract(first, user=self.user, reason='撤销旧版')
        self.assertEqual(self._value().value, 120)
        engine.terminate_contract(second, user=self.user, reason='撤销新版')
        self.assertEqual(self._value().value, 100)

    def test_tracked_reversal_preserves_later_legacy_effect(self):
        from apps.competition.fieldlogs.models import FieldChange
        from apps.competition.management.commands.audit_contract_balances import inspect_balances
        from .ledger import field_chain

        self._field()
        CompanyFieldValue.objects.create(company=self.company, field_key='cash', value=100, version=1)
        first, second = self._contract(), self._contract()
        for contract in (first, second):
            engine.apply_effects(contract, [Effect.add('buyer', 'cash', 20)],
                                 source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        FieldChange.objects.filter(contract=second).delete()
        self.assertEqual(engine.termination_preview(first, self.user)['changes'][0]['after'], 120)
        engine.terminate_contract(first, user=self.user, reason='撤销新版')
        self.assertEqual(self._value().value, 120)
        self.assertEqual(field_chain(self.company.pk, 'cash')['drift'], 0)
        self.assertEqual([r.get('contractId') for r in inspect_balances()], [second.pk])
        engine.terminate_contract(second, user=self.user, reason='撤销旧版')
        self.assertEqual(self._value().value, 100)

    def test_audit_legacy_only_balance(self):
        from apps.competition.fieldlogs.models import FieldChange
        from apps.competition.management.commands.audit_contract_balances import inspect_balances

        self._field()
        row = CompanyFieldValue.objects.create(company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract()
        engine.apply_effects(contract, [Effect.add('buyer', 'cash', 20)],
                             source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        FieldChange.objects.filter(contract=contract).delete()
        self.assertEqual([r.get('contractId') for r in inspect_balances()], [contract.pk])
        row.value = 777
        row.save(update_fields=['value'])
        warning, drift = list(inspect_balances())
        self.assertEqual(warning['contractId'], contract.pk)
        self.assertEqual((drift['expected'], drift['actual']), (120, 777))

    def test_unknown_legacy_gap_blocks_reversal(self):
        from apps.competition.fieldlogs.models import FieldChange

        self._field()
        row = CompanyFieldValue.objects.create(company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract()
        engine.apply_effects(contract, [Effect.set('buyer', 'cash', 80)],
                             source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        FieldChange.objects.filter(contract=contract).delete()
        CompanyFieldValue.objects.filter(pk=row.pk).update(value=90)
        with self.assertRaisesMessage(ContractError, '对账'):
            engine.termination_preview(contract, self.user)
        with self.assertRaisesMessage(ContractError, '对账'):
            engine.terminate_contract(contract, user=self.user, reason='回滚')
        row.refresh_from_db()
        self.assertEqual(row.value, 90)

    def test_scalar_set_rollback_replays_later_contract_add(self):
        self._field()
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=100, version=1)
        first = self._contract()
        second = self._contract()
        engine.apply_effects(
            first, [Effect.set('buyer', 'cash', 80)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        engine.apply_effects(
            second, [Effect.add('buyer', 'cash', 10)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        self.assertEqual(self._value().value, 90)

        engine.rollback_round(first, operator=self.user)

        self.assertEqual(self._value().value, 110)

    def test_scalar_set_rollback_preserves_later_manual_set(self):
        definition = self._field()
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract()
        engine.apply_effects(
            contract, [Effect.set('buyer', 'cash', 80)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        error, _row = _apply_manual_field_change(
            self.company, 'cash', 90, definition, None, None,
            self.user, 'test-screen')
        self.assertIsNone(error)

        engine.rollback_round(contract, operator=self.user)

        self.assertEqual(self._value().value, 90)

    def test_scalar_set_rollback_preserves_later_fiscal_timer(self):
        from apps.competition.fiscal import services as fiscal_services

        field = self._field()
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract()
        engine.apply_effects(
            contract, [Effect.set('buyer', 'cash', 80)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        field.timer_enabled = True
        field.timer_trigger = IndustryField.TimerTrigger.FY_START
        field.timer_op = 'SET'
        field.timer_value = 90
        field.save(update_fields=[
            'timer_enabled', 'timer_trigger', 'timer_op', 'timer_value',
        ])
        fiscal_services.open_fiscal_year(user=self.user)
        self.assertEqual(float(self._value().value), 90)

        engine.rollback_round(contract, operator=self.user)

        self.assertEqual(float(self._value().value), 90)

    def test_scalar_set_rollback_preserves_later_stock_set(self):
        from apps.competition.stock.fundamentals import write_field_value_in_tx

        field = self._field()
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=100, version=1)
        contract = self._contract()
        engine.apply_effects(
            contract, [Effect.set('buyer', 'cash', 80)],
            source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        write_field_value_in_tx(self.company.id, field.id, '90')

        engine.rollback_round(contract, operator=self.user)

        self.assertEqual(float(self._value().value), 90)
