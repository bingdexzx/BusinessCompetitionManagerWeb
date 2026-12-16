"""无财年合同落账测试（拷问决策③）：创建时无进行中财年的合同（fiscal_year=None），
在财年开启后落账，财务字段动态挂到落账时的当前 OPEN 财年——效果写入、字段行、
合同记录本身都归属该财年，不再落进「最新（可能已关闭）财年行」。
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db
from plugins_runtime.api import Effect

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class _CashModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = [{'key': 'amount', 'label': '金额', 'type': 'NUMBER'}]

    @staticmethod
    def check(contract_ctx):
        return []

    @staticmethod
    def apply(contract_ctx):
        return [Effect('buyer', 'cash', 'ADD', contract_ctx.input('amount') or 0)]


class NoFiscalYearPostingTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='无财年落账赛', code='NFY', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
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
