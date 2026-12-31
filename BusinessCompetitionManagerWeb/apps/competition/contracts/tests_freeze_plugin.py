"""超时只提醒，插件异常转业务错误。"""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract
from apps.competition.ledger.models import ContractFreeze
from apps.common.testing import CompetitionTestCase

User = get_user_model()

class _BoomModule:
    PARTY_ROLES = []
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        raise ZeroDivisionError('boom-check')

    @staticmethod
    def apply(context):
        raise KeyError('boom-apply')

class _OkModule:
    PARTY_ROLES = []
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        return []

    @staticmethod
    def apply(context):
        return []

class FreezeAndPluginTests(CompetitionTestCase):
    competition_name = '冻结超时赛'
    competition_code = 'FRZ'

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='冻结公司')
        self.user = User.objects.create_user(
            username='frz_user', password='x' * 12, email='frz@test.local')
        self.contract = Contract.objects.create(
            contract_type_key='purchase', name='冻结合同',
            status=Contract.Status.MOD_EDITING,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='FRZ-FY0-00001', round_no=1,
            created_by=self.user.id)

    def _freeze(self, hours_ago: float):
        freeze = ContractFreeze.objects.create(
            contract=self.contract, company=self.company,
            field_key=engine.ALL_FIELDS, reason='修改中')
        frozen_at = timezone.now() - timedelta(hours=hours_ago)
        ContractFreeze.objects.filter(pk=freeze.pk).update(frozen_at=frozen_at)
        return freeze

    def test_fresh_freeze_blocks_field_write(self):
        self._freeze(hours_ago=1)
        with self.assertRaises(engine.ContractError):
            engine.assert_field_writable(self.company.id, 'cash')

    def test_overdue_freeze_still_blocks_writes(self):
        self._freeze(hours_ago=engine.OVERDUE_HOURS + 1)
        with self.assertRaises(engine.ContractError):
            engine.assert_field_writable(self.company.id, 'cash')
        self.assertIsNone(ContractFreeze.objects.get(contract=self.contract).unfrozen_at)

    def test_overdue_freeze_still_blocks_execution(self):
        self._freeze(hours_ago=engine.OVERDUE_HOURS + 1)
        other = Contract.objects.create(
            contract_type_key='purchase', name='另一张合同',
            status=Contract.Status.PENDING_EXEC,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='FRZ-FY0-00002', round_no=0,
            created_by=self.user.id)
        with mock.patch.object(engine, 'load_contract_module', return_value=_OkModule):
            with self.assertRaises(engine.ContractError):
                engine.execute_and_post(other, operator=self.user)
        self.assertEqual(other.status, Contract.Status.PENDING_EXEC)

    def test_plugin_exception_becomes_business_error(self):
        from apps.global_.memberships.models import CompetitionMembership
        CompetitionMembership.objects.create(
            competition=self.competition, user=self.user, identity='ADMIN',
            managed_companies=[self.company.pk])
        draft = Contract.objects.create(
            contract_type_key='purchase', name='插件异常草稿',
            status=Contract.Status.DRAFT,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='', round_no=0, created_by=self.user.id)
        with mock.patch.object(engine, 'load_contract_module', return_value=_BoomModule):
            with self.assertRaises(engine.ContractError) as caught:
                engine.submit_contract(draft, user=self.user)
        self.assertIn('插件执行失败', str(caught.exception))

    def test_plugin_apply_exception_becomes_business_error(self):
        contract = Contract.objects.create(
            contract_type_key='purchase', name='异常合同',
            status=Contract.Status.PENDING_EXEC,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='FRZ-FY0-00003', round_no=0,
            created_by=self.user.id)
        with mock.patch.object(engine, 'load_contract_module', return_value=_BoomModule):
            with self.assertRaises(engine.ContractError) as caught:
                engine.execute_and_post(contract, operator=self.user)
        self.assertIn('插件执行失败', str(caught.exception))
