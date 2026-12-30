"""普通合同不能跨年改写关账快照与下一年期初值。"""

from unittest import mock

from django.contrib.auth import get_user_model

from apps.common.testing import CompetitionTestCase
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYearBackup
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from plugins_runtime.api import Effect


class _AddBankModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = [{'key': 'amount', 'label': '金额', 'type': 'NUMBER'}]

    @staticmethod
    def check(context):
        return []

    @staticmethod
    def apply(context):
        return [Effect.add('buyer', 'bank', context.input_number('amount'))]


class SnapshotPropagationTests(CompetitionTestCase):
    competition_name = '快照跨年刷新赛'
    competition_code = 'SNPROP'

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username='snap_prop_user', password='x' * 12,
            email='snap_prop@test.local', is_superuser=True)
        self.company = Company.objects.create(name='快照测试公司')
        IndustryField.objects.create(
            field_key='bank', name='银行账户', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY)
        self.fy0 = fiscal_services.open_fiscal_year(user=self.user)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='bank', value=100, version=1)

    def _snapshot(self, fy, stage):
        return FiscalFieldSnapshot.objects.get(
            fiscal_year=fy, stage=stage, scope=FiscalFieldSnapshot.Scope.COMPANY,
            company=self.company, field_key='bank').value

    def test_pending_contract_cannot_change_closed_snapshots(self):
        with mock.patch.object(
                engine, 'load_contract_module_simple', return_value=_AddBankModule), \
                mock.patch.object(
                    engine, 'load_contract_module', return_value=_AddBankModule):
            contract = engine.create_contract(
                contract_type_key='snapshot_propagation', plugin_version='1.0.0',
                name='跨年快照合同',
                parties=[{'role': 'buyer', 'companyId': self.company.id}],
                inputs={'amount': 10}, user=self.user)
            engine.submit_contract(contract, user=self.user)
            fiscal_services.close_fiscal_year(user=self.user)
            fy1 = fiscal_services.open_fiscal_year(user=self.user)
            with self.assertRaisesMessage(engine.ContractError, '财年已关闭'):
                engine.confirm_party(contract, user=self.user)
            self.assertFalse(contract.confirmations.exists())

        self.assertEqual(self._snapshot(self.fy0, 'OPEN'), 0)
        self.assertEqual(self._snapshot(self.fy0, 'CLOSE'), 100)
        # 当前财年开始快照 = 上年结束快照（受影响字段）
        self.assertEqual(self._snapshot(fy1, 'OPEN'), 100)
        backup = FiscalYearBackup.objects.get(
            fiscal_year=self.fy0, company=self.company)
        self.assertEqual(backup.snapshot['bank'], 100)
