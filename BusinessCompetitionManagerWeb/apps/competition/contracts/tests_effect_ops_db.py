"""容器字段效果落账/回滚：DICT/LIST 的 ADD 语义走真实引擎路径。"""

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.errors import ContractError
from apps.competition.contracts.models import Contract
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from plugins_runtime.api import Effect
from apps.common.testing import CompetitionTestCase

class ContainerEffectTests(CompetitionTestCase):
    competition_name = '容器效果赛'
    competition_code = 'CBOX'

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='容器公司')
        self.user = get_user_model().objects.create_user(
            username='container_user', password='x' * 12,
            email='container@test.local')
        IndustryField.objects.create(
            field_key='guquan', name='股权结构', field_type=IndustryField.FieldType.DICT,
            data_table=IndustryField.DataTable.ENTITY, default_value={'A': 1})
        IndustryField.objects.create(
            field_key='tags', name='标签', field_type=IndustryField.FieldType.LIST,
            data_table=IndustryField.DataTable.ENTITY, default_value=['a'])
        IndustryField.objects.create(
            field_key='empty_dict', name='空字典', field_type=IndustryField.FieldType.DICT,
            data_table=IndustryField.DataTable.ENTITY, default_value={})
        self._set('guquan', {'A': 1})
        self._set('tags', ['a'])
        self.contract = Contract.objects.create(
            contract_type_key='purchase', name='容器合同', status=Contract.Status.POSTED,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='CBOX-FY0-00001', round_no=0,
            numbered_at=timezone.now(), posted_at=timezone.now(),
            created_by=self.user.id)

    def _set(self, key, value):
        CompanyFieldValue.objects.update_or_create(
            company=self.company, field_key=key, fiscal_year=None,
            defaults={'value': value, 'version': 1})

    def _other_contract(self, number):
        return Contract.objects.create(
            contract_type_key='purchase', name='后一张容器合同',
            status=Contract.Status.POSTED,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number=number, round_no=0,
            numbered_at=timezone.now(), posted_at=timezone.now(),
            created_by=self.user.id)

    def test_repeated_reversal_preserves_empty_mapping(self):
        other = self._other_contract('CBOX-FY0-00002')
        for contract, key in [(self.contract, 'A'), (other, 'B')]:
            engine.apply_effects(contract, [Effect.add('buyer', 'empty_dict', {key: 1})],
                                 source='EXECUTE', operator=self.user)
        engine.rollback_round(self.contract, operator=self.user)
        engine.rollback_round(other, operator=self.user)
        self.assertEqual(self._value('empty_dict'), {})

    def test_dict_add_merges_and_rollback_restores(self):
        engine.apply_effects(
            self.contract,
            [Effect.add('buyer', 'guquan', {'B': 2, 'A': 9})],
            source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 10, 'B': 2})

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 1})

    def test_list_add_unions_and_sub_removes(self):
        engine.apply_effects(
            self.contract,
            [Effect.add('buyer', 'tags', ['a', 'b'])],
            source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('tags'), ['a', 'b'])

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('tags'), ['a'])

    def test_rollback_keeps_later_contract_dict_change(self):
        """落账后另一张合同又改了同一字典：回滚只撤自己的键，别人的保留。"""
        engine.apply_effects(
            self.contract, [Effect.add('buyer', 'guquan', {'B': 2})],
            source='EXECUTE', operator=self.user)
        later = self._other_contract('CBOX-FY0-00002')
        engine.apply_effects(
            later, [Effect.add('buyer', 'guquan', {'C': 3})],
            source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 1, 'B': 2, 'C': 3})

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 1, 'C': 3})

    def test_rollback_set_dict_keeps_later_contract_dict_change(self):
        """字典 SET 落账后又被别的合同改键：回滚只撤 SET 改过的键，后续键保留。"""
        engine.apply_effects(
            self.contract, [Effect.set('buyer', 'guquan', {'B': 2})],
            source='EXECUTE', operator=self.user)
        later = self._other_contract('CBOX-FY0-00004')
        engine.apply_effects(
            later, [Effect.add('buyer', 'guquan', {'C': 3})],
            source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('guquan'), {'B': 2, 'C': 3})

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 1, 'C': 3})

    def test_rollback_set_dict_keeps_later_manual_value_change(self):
        """字典 SET 后被手工改过同名键/新增键：冲突键保留当前值，未变键回退旧值。"""
        engine.apply_effects(
            self.contract, [Effect.set('buyer', 'guquan', {'A': 2, 'B': 3})],
            source='EXECUTE', operator=self.user)
        self._set('guquan', {'A': 2, 'B': 9, 'M': 4})

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 1, 'B': 9, 'M': 4})

    def test_rollback_keeps_later_contract_list_change(self):
        engine.apply_effects(
            self.contract, [Effect.add('buyer', 'tags', ['b'])],
            source='EXECUTE', operator=self.user)
        later = self._other_contract('CBOX-FY0-00003')
        engine.apply_effects(
            later, [Effect.add('buyer', 'tags', ['c'])],
            source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('tags'), ['a', 'b', 'c'])

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('tags'), ['a', 'c'])

    def test_rollback_keeps_manual_dict_edit(self):
        """落账后有人手工补了字典项：回滚不能把他的改动一起抹掉。"""
        engine.apply_effects(
            self.contract, [Effect.add('buyer', 'guquan', {'B': 2})],
            source='EXECUTE', operator=self.user)
        self._set('guquan', {'A': 1, 'B': 2, 'M': 9})

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('guquan'), {'A': 1, 'M': 9})

    def test_rollback_restores_empty_dict_when_field_had_no_value(self):
        """字段原本没有值行：回滚恢复空字典，不在字典字段里留下数字 0。"""
        engine.apply_effects(
            self.contract, [Effect.add('buyer', 'empty_dict', {'A': 1})],
            source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('empty_dict'), {'A': 1})

        engine.rollback_round(self.contract, operator=self.user)
        self.assertEqual(self._value('empty_dict'), {})

    def test_number_field_rejects_non_numeric(self):
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY, default_value=0)
        self._set('cash', 100)
        with self.assertRaises(ContractError):
            engine.apply_effects(
                self.contract, [Effect.set('buyer', 'cash', '不是数字')],
                source='EXECUTE', operator=self.user)
        self.assertEqual(self._value('cash'), 100)

    def _value(self, key):
        row = CompanyFieldValue.objects.get(
            company=self.company, field_key=key, fiscal_year=None)
        return row.value
