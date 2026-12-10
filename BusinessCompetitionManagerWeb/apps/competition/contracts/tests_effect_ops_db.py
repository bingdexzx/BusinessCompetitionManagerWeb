"""容器字段效果落账/回滚：DICT/LIST 的 ADD 语义走真实引擎路径。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.errors import ContractError
from apps.competition.contracts.models import Contract
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db
from plugins_runtime.api import Effect

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class ContainerEffectTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='容器效果赛', code='CBOX', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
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
