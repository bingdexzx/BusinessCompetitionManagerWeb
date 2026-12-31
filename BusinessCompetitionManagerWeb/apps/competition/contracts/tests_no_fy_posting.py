"""无财年合同落账测试（拷问决策③）：创建时无进行中财年的合同（fiscal_year=None），
在财年开启后落账，财务字段动态挂到落账时的当前 OPEN 财年——效果写入、字段行、
合同记录本身都归属该财年，不再落进「最新（可能已关闭）财年行」。
"""

from django.contrib.auth import get_user_model

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from plugins_runtime.api import Effect
from apps.common.testing import CompetitionTestCase

class _CashModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = [{'key': 'amount', 'label': '金额', 'type': 'NUMBER'}]

    @staticmethod
    def check(contract_ctx):
        return []

    @staticmethod
    def apply(contract_ctx):
        return [Effect('buyer', 'cash', 'ADD', contract_ctx.input('amount') or 0)]

class NoFiscalYearPostingTests(CompetitionTestCase):
    competition_name = '无财年落账赛'
    competition_code = 'NFY'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='nfy_user', password='x' * 12, email='nfy@test.local',
            is_superuser=True)
        self.company = Company.objects.create(name='买方公司')
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.FINANCE)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=1000, version=1)
        self._orig_load = engine.load_contract_module
        self._orig_load_simple = engine.load_contract_module_simple
        engine.load_contract_module = lambda contract: _CashModule
        engine.load_contract_module_simple = lambda key, version: _CashModule

    def tearDown(self):
        engine.load_contract_module = self._orig_load
        engine.load_contract_module_simple = self._orig_load_simple
        ctx.clear_request_context()

    def _create_contract(self):
        return engine.create_contract(
            contract_type_key='cash_transfer',
            plugin_version='1.0.0',
            name='无财年合同',
            parties=[{'role': 'buyer', 'companyId': self.company.id}],
            inputs={'amount': 100},
            user=self.user,
        )

    def test_chain_uses_exact_year_and_latest_finance_row(self):
        from .ledger import field_chain
        for _ in range(2):
            fiscal_services.open_fiscal_year(user=self.user)
            contract = self._create_contract()
            engine.submit_contract(contract, user=self.user)
            engine.confirm_party(contract, user=self.user)
            fiscal_services.close_fiscal_year(user=self.user)
        chain = field_chain(self.company.pk, 'cash')
        self.assertEqual(len(chain['nodes']), 1)
        self.assertEqual(chain['currentValue'], 1200)
        self.assertEqual(chain['drift'], 0)

    def test_posting_after_fiscal_year_opened_targets_open_fy(self):
        contract = self._create_contract()
        self.assertIsNone(contract.fiscal_year_id)  # 创建时无进行中财年

        fy = fiscal_services.open_fiscal_year(user=self.user)
        contract.refresh_from_db()
        self.assertIsNone(contract.fiscal_year_id)  # 开财年不改历史合同

        engine.submit_contract(contract, user=self.user)
        contract.refresh_from_db()
        engine.confirm_party(contract, user=self.user)  # 确认链完成自动落账

        contract.refresh_from_db()
        # 落账动态挂到当前 OPEN 财年：合同记录与字段行都归属 FY0
        self.assertEqual(contract.fiscal_year_id, fy.id)
        row = CompanyFieldValue.objects.filter(
            company=self.company, field_key='cash', fiscal_year=fy).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.value, 1100)

    def test_between_years_cannot_fall_back_to_closed_finance_values(self):
        fy = fiscal_services.open_fiscal_year(user=self.user)
        fiscal_services.close_fiscal_year(user=self.user)
        contract = self._create_contract()
        engine.submit_contract(contract, user=self.user)
        rows = CompanyFieldValue.objects.filter(company=self.company, field_key='cash', fiscal_year=fy)
        before = list(rows.values_list('value', flat=True))
        with self.assertRaisesMessage(engine.ContractError, '当前没有开放财年'):
            engine.confirm_party(contract, user=self.user)
        self.assertEqual(list(rows.values_list('value', flat=True)), before)
        self.assertFalse(contract.effects.exists())

    def test_closed_year_blocks_termination_and_modification(self):
        fiscal_services.open_fiscal_year(user=self.user)
        contract = self._create_contract()
        engine.submit_contract(contract, user=self.user)
        engine.confirm_party(contract, user=self.user)
        fiscal_services.close_fiscal_year(user=self.user)
        for action in (engine.terminate_contract, engine.request_modify):
            with self.assertRaisesMessage(engine.ContractError, '财年已关闭'):
                action(contract, user=self.user, reason='跨年')
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.POSTED)

    def test_posting_without_any_fiscal_year_keeps_legacy_behavior(self):
        contract = self._create_contract()
        engine.submit_contract(contract, user=self.user)
        contract.refresh_from_db()
        engine.confirm_party(contract, user=self.user)

        contract.refresh_from_db()
        self.assertIsNone(contract.fiscal_year_id)
        # 无财年可挂：落回无财年行（建档口径），行为不变
        row = CompanyFieldValue.objects.filter(
            company=self.company, field_key='cash', fiscal_year__isnull=True).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.value, 1100)

    def _post_cash(self):
        contract = self._create_contract()
        engine.submit_contract(contract, user=self.user)
        engine.confirm_party(contract, user=self.user)
        return contract

    def test_submit_binds_year_before_first_signature(self):
        contract = self._create_contract()
        year = fiscal_services.open_fiscal_year(user=self.user)
        engine.submit_contract(contract, user=self.user)
        self.assertEqual(contract.fiscal_year_id, year.pk)
        fiscal_services.close_fiscal_year(user=self.user)
        fiscal_services.open_fiscal_year(user=self.user)
        with self.assertRaisesMessage(engine.ContractError, '财年已关闭'):
            engine.confirm_party(contract, user=self.user)

    def test_seeded_balance_cannot_be_reversed_twice(self):
        contract = self._post_cash()
        fiscal_services.open_fiscal_year(user=self.user)
        for action in (engine.request_modify, engine.terminate_contract):
            with self.assertRaisesMessage(engine.ContractError, '跨期'):
                action(contract, user=self.user, reason='核对结转')
        self.assertFalse(contract.freezes.exists())

    def test_backfill_carries_into_opening_and_reverses(self):
        from apps.competition.fiscal.models import FiscalYearBackup, FiscalFieldSnapshot

        fiscal_services.open_fiscal_year(user=self.user)
        self._post_cash()
        fiscal_services.close_fiscal_year(user=self.user)
        fiscal_services.open_fiscal_year(user=self.user)
        old = fiscal_services.close_fiscal_year(user=self.user)
        self.assertEqual(FiscalYearBackup.objects.get(
            fiscal_year=old, company=self.company).snapshot['cash'], 1100)
        # 模拟旧比赛留下建档余额，校正读取不能改写备份。
        FiscalYearBackup.objects.filter(fiscal_year=old, company=self.company).update(snapshot={'cash': 1000})
        current = fiscal_services.open_fiscal_year(user=self.user)
        self._post_cash()
        retro = engine.create_contract(
            contract_type_key='cash_transfer', plugin_version='1.0.0', name='补录',
            parties=[{'role': 'buyer', 'companyId': self.company.pk}],
            inputs={'amount': 10}, user=self.user, is_backfill=True, fiscal_year=old)
        engine.review_backfill(retro, user=self.user, approve=True)
        engine.submit_contract(retro, user=self.user)
        engine.confirm_party(retro, user=self.user)
        for opening, live in [(1110, 1210), (1100, 1200)]:
            if live == 1200:
                engine.terminate_contract(retro, user=self.user, reason='撤销')
            self.assertEqual(FiscalFieldSnapshot.objects.get(
                company=self.company, fiscal_year=current, stage='OPEN', field_key='cash').value, opening)
            self.assertEqual(CompanyFieldValue.objects.get(
                company=self.company, fiscal_year=current, field_key='cash').value, live)
