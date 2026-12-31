"""补录财报字段同步：落账前基准、当前无财年行、终止/修改回滚。"""

from django.contrib.auth import get_user_model

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract
from apps.competition.fiscal.models import FiscalYear, FiscalYearBackup
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from plugins_runtime.api import Effect
from apps.common.testing import CompetitionTestCase

class _BackfillSyncModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = [{'key': 'mode', 'label': '模式', 'type': 'TEXT'}]

    @staticmethod
    def check(contract_ctx):
        return []

    @staticmethod
    def apply(contract_ctx):
        if contract_ctx.input_text('mode', 'both') == 'cash_only':
            return [Effect('buyer', 'cash', 'SUB', 20)]
        return [
            Effect('buyer', 'cash', 'SUB', 20),
            Effect('buyer', 'bonus', 'ADD', 30),
        ]

class BackfillSyncTests(CompetitionTestCase):
    competition_name = '补录同步测试赛'
    competition_code = 'BFSYNC'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='bfsync_admin', password='x' * 12,
            email='bfsync@test.local', is_superuser=True)
        self.company = Company.objects.create(name='同步公司')
        self.fy0 = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.CLOSED)
        for key, name in (('cash', '现金'), ('bonus', '奖金')):
            IndustryField.objects.create(
                field_key=key, name=name, field_type='NUMBER',
                data_table=IndustryField.DataTable.FINANCE)
            CompanyFieldValue.objects.create(
                company=self.company, field_key=key, fiscal_year=self.fy0,
                value=100, version=1)
        FiscalYearBackup.objects.create(
            fiscal_year=self.fy0, company=self.company,
            snapshot={'cash': 100, 'bonus': 100})
        self._orig_load = engine.load_contract_module
        engine.load_contract_module = lambda contract: _BackfillSyncModule

    def tearDown(self):
        engine.load_contract_module = self._orig_load
        ctx.clear_request_context()

    def _create(self, mode='both'):
        return Contract.objects.create(
            contract_type_key='backfill_sync', name='补录同步',
            status=Contract.Status.BACKFILL_REVIEW,
            parties=[{'role': 'buyer', 'companyId': self.company.id}],
            inputs={'mode': mode}, fiscal_year=self.fy0,
            created_by=self.user.id, is_backfill=True,
        )

    def _post(self, contract):
        engine.review_backfill(contract, user=self.user, approve=True)
        engine.submit_contract(contract, user=self.user)
        engine.confirm_party(contract, user=self.user)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.POSTED)

    def _value(self, field_key, *, target=False):
        filters = {'company': self.company, 'field_key': field_key}
        if target:
            filters['fiscal_year'] = self.fy0
        else:
            filters['fiscal_year__isnull'] = True
        return float(CompanyFieldValue.objects.get(**filters).value)

    def test_post_syncs_effect_to_current_without_double_apply(self):
        contract = self._create()
        self._post(contract)
        self.assertEqual(self._value('cash', target=True), 80.0)
        self.assertEqual(self._value('bonus', target=True), 130.0)
        self.assertEqual(self._value('cash'), 80.0)
        self.assertEqual(self._value('bonus'), 130.0)

    def test_existing_no_year_current_uses_that_baseline(self):
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=500, version=1)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='bonus', value=600, version=1)
        contract = self._create()
        self._post(contract)
        self.assertEqual(self._value('cash'), 480.0)
        self.assertEqual(self._value('bonus'), 630.0)

        engine.terminate_contract(contract, user=self.user, reason='终止测试')
        self.assertEqual(self._value('cash'), 500.0)
        self.assertEqual(self._value('bonus'), 600.0)
        self.assertEqual(self._value('cash', target=True), 100.0)
        self.assertEqual(self._value('bonus', target=True), 100.0)

    def test_current_year_receives_only_delta_and_termination_restores_it(self):
        from unittest.mock import patch
        current = FiscalYear.objects.create(year=1, status=FiscalYear.Status.OPEN)
        row = CompanyFieldValue.objects.create(company=self.company, fiscal_year=current,
                                               field_key='cash', value=150, version=1)
        contract = self._create()
        with patch.object(_BackfillSyncModule, 'apply', return_value=[Effect.set('buyer', 'cash', 80)]):
            self._post(contract)
        row.refresh_from_db()
        self.assertEqual(row.value, 130)
        self.assertEqual(contract.backfill_syncs.get().fiscal_year_id, current.pk)
        engine.terminate_contract(contract, user=self.user, reason='撤销')
        row.refresh_from_db()
        self.assertEqual(row.value, 150)
        self.assertEqual(self._value('cash', target=True), 100)

    def _check_later_set(self, first_effect):
        from unittest.mock import patch
        from .ledger import field_chain
        from apps.competition.management.commands.audit_contract_balances import inspect_balances

        current = FiscalYear.objects.create(year=1, status=FiscalYear.Status.OPEN)
        row = CompanyFieldValue.objects.create(company=self.company, fiscal_year=current,
                                               field_key='cash', value=150, version=1)
        first, second = self._create(), self._create()
        for contract, effect in [(first, first_effect), (second, Effect.set('buyer', 'cash', 50))]:
            with patch.object(_BackfillSyncModule, 'apply', return_value=[effect]):
                self._post(contract)
        for contract, expected in [(first, 50), (second, 100)]:
            engine.terminate_contract(contract, user=self.user, reason='撤销')
            row.refresh_from_db()
            self.assertEqual(self._value('cash', target=True), expected)
            self.assertEqual(row.value, expected + 50)
            self.assertEqual(field_chain(self.company.pk, 'cash')['drift'], 0)
            self.assertEqual(list(inspect_balances()), [])

    def test_later_set_shadows_earlier_set(self):
        self._check_later_set(Effect.set('buyer', 'cash', 80))

    def test_later_set_shadows_earlier_add(self):
        self._check_later_set(Effect.add('buyer', 'cash', 30))

    def test_audit_checks_sync_and_rollback_links(self):
        from apps.competition.fieldlogs.models import FieldChange
        from apps.competition.management.commands.audit_contract_balances import inspect_balances

        current = FiscalYear.objects.create(year=1, status='OPEN')
        contract = self._create('cash_only')
        self._post(contract)
        self.assertEqual(list(inspect_balances()), [])
        engine.terminate_contract(contract, user=self.user, reason='核对')
        self.assertEqual(list(inspect_balances()), [])
        FieldChange.objects.filter(contract=contract, fiscal_year=current,
                                   role=FieldChange.Role.ROLLBACK).delete()
        self.assertTrue(any('撤销流水' in r.get('error', '') for r in inspect_balances()))
        contract.backfill_syncs.all().delete()
        FieldChange.objects.filter(contract=contract, role=FieldChange.Role.BACKFILL_SYNC).delete()
        errors = [r.get('error') for r in inspect_balances()]
        self.assertIn('缺少补录同步记录', errors)
        self.assertIn('补录同步流水缺失或重复', errors)

    def test_closed_sync_blocks_modification_before_freeze(self):
        from .permissions import available_actions
        year = FiscalYear.objects.create(year=1, status='OPEN')
        contract = self._create()
        self._post(contract)
        year.status = 'CLOSED'
        year.save()
        self.assertNotIn('requestModify', available_actions(contract, self.user))
        with self.assertRaisesMessage(engine.ContractError, '同步财年已关闭'):
            engine.request_modify(contract, user=self.user, reason='更新')
        self.assertFalse(contract.freezes.exists())

    def test_history_and_live_formulas_have_separate_inputs(self):
        live = FiscalYear.objects.create(year=1, status='OPEN')
        for key, table, formula in [('rate', 'FINANCE', ''), ('total', 'FINANCE', 'cash + rate'),
                                    ('quota', 'ENTITY', 'cash * 0.5')]:
            IndustryField.objects.create(field_key=key, name=key, field_type='NUMBER',
                                         data_table=table, is_calculated=bool(formula), formula=formula)
        for key, value in [('cash', 150), ('rate', 300)]:
            CompanyFieldValue.objects.create(company=self.company, field_key=key,
                                             fiscal_year=live, value=value, version=1)
        contract = self._create('cash_only')
        self._post(contract)
        self.assertEqual(self._value('total', target=True), 80)
        self.assertEqual(self._value('quota'), 65)
        engine.terminate_contract(contract, user=self.user, reason='撤销')
        self.assertEqual(self._value('quota'), 75)

    def test_sync_reversal_preserves_later_legacy_effect(self):
        from unittest.mock import patch
        from apps.competition.fieldlogs.models import FieldChange, FieldLog

        current = FiscalYear.objects.create(year=1, status=FiscalYear.Status.OPEN)
        row = CompanyFieldValue.objects.create(company=self.company, fiscal_year=current,
                                               field_key='cash', value=150, version=1)
        contract = self._create()
        with patch.object(_BackfillSyncModule, 'apply', return_value=[Effect.add('buyer', 'cash', 30)]):
            self._post(contract)
        legacy = Contract.objects.create(contract_type_key='test', parties=contract.parties,
                                         created_by=self.user.pk, status=Contract.Status.POSTED,
                                         fiscal_year=current)
        engine.apply_effects(legacy, [Effect.add('buyer', 'cash', 20)],
                             source=FieldLog.Source.CONTRACT_POST, operator=self.user)
        FieldChange.objects.filter(contract=legacy).delete()
        engine.terminate_contract(contract, user=self.user, reason='撤销补录')
        row.refresh_from_db()
        self.assertEqual(row.value, 170)
        self.assertEqual(self._value('cash', target=True), 100)
        engine.terminate_contract(legacy, user=self.user, reason='撤销旧合同')
        row.refresh_from_db()
        self.assertEqual(row.value, 150)

    def test_terminate_restores_target_and_current_values(self):
        contract = self._create()
        self._post(contract)
        engine.terminate_contract(contract, user=self.user, reason='终止测试')
        self.assertEqual(self._value('cash', target=True), 100.0)
        self.assertEqual(self._value('bonus', target=True), 100.0)
        self.assertEqual(self._value('cash'), 100.0)
        self.assertEqual(self._value('bonus'), 100.0)

    def test_modify_removed_field_reverts_old_sync_and_keeps_new(self):
        contract = self._create()
        self._post(contract)
        engine.request_modify(contract, user=self.user, reason='去掉奖金补录')
        engine.review_modify(contract, user=self.user, approve=True)
        engine.submit_changes(contract, user=self.user, inputs={'mode': 'cash_only'})
        engine.review_modify(contract, user=self.user, approve=True)
        engine.confirm_party(contract, user=self.user)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.POSTED)
        self.assertEqual(self._value('cash', target=True), 80.0)
        self.assertEqual(self._value('bonus', target=True), 100.0)
        self.assertEqual(self._value('cash'), 80.0)
        self.assertEqual(self._value('bonus'), 100.0)
