"""合同创建时运行插件检查：通过才保存草稿，失败返回结构化问题。"""

from unittest import mock

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.common.testing import CompetitionTestCase
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.errors import CheckFailedError
from apps.competition.contracts.models import Contract, ContractCheck
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.memberships.models import CompetitionMembership


class _CreateCheckModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = [{'key': 'amount', 'label': '金额', 'type': 'NUMBER'}]

    @staticmethod
    def check(context):
        cash = context.company_field('buyer', 'cash', 0)
        amount = context.input_number('amount')
        return ['买方资金不足'] if cash < amount else []

    @staticmethod
    def apply(context):
        return []


class ContractCreateCheckTests(CompetitionTestCase):
    competition_name = '创建检查测试赛'
    competition_code = 'CRCHK'

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='创建检查公司')
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', value=150, version=1)
        self.user = get_user_model().objects.create_user(
            username='create_check_user', password='x' * 12,
            email='create_check@test.local')
        CompetitionMembership.objects.create(
            user=self.user, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[self.company.id])

    def _create(self, amount):
        return engine.create_contract(
            contract_type_key='create_check', plugin_version='1.0.0', name='创建检查合同',
            parties=[{'role': 'buyer', 'companyId': self.company.id}],
            inputs={'amount': amount}, user=self.user)

    def test_passed_create_saves_draft_and_records_create_check(self):
        with mock.patch.object(
                engine, 'load_contract_module_simple', return_value=_CreateCheckModule):
            contract = self._create(100)
        self.assertEqual(contract.status, Contract.Status.DRAFT)
        check = ContractCheck.objects.get(contract=contract)
        self.assertEqual(check.checkpoint, ContractCheck.Checkpoint.CREATE)
        self.assertTrue(check.passed)
        self.assertEqual(check.basis, {'buyer': {'cash': 150}})

    def test_failed_create_does_not_save_contract(self):
        with mock.patch.object(
                engine, 'load_contract_module_simple', return_value=_CreateCheckModule):
            with self.assertRaises(CheckFailedError) as caught:
                self._create(200)
        self.assertEqual(Contract.objects.count(), 0)
        payload = caught.exception.check_record
        self.assertIsNone(payload['contract'])
        self.assertEqual(payload['checkpoint'], 'CREATE')
        self.assertEqual(payload['problems'], ['买方资金不足'])

    def test_create_api_returns_structured_check_failure(self):
        client = APIClient()
        client.force_authenticate(self.user)
        url = f'/api/competitions/{self.cid}/contracts'
        payload = {
            'contractTypeKey': 'create_check',
            'pluginVersion': '1.0.0',
            'name': '创建检查合同',
            'parties': [{'role': 'buyer', 'companyId': self.company.id}],
            'inputs': {'amount': 200},
        }
        with mock.patch.object(
                engine, 'load_contract_module_simple', return_value=_CreateCheckModule):
            response = client.post(url, payload, format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 400, response.content)
        body = response.json()
        self.assertIn('检查未通过', body['message'])
        self.assertEqual(body['details'], {
            'kind': 'contractCheck',
            'checkpoint': 'CREATE',
            'checkpointLabel': '创建合同检查',
            'passed': False,
            'count': 1,
            'problems': ['买方资金不足'],
            'contractId': None,
        })
        self.assertEqual(Contract.objects.using(self.alias).count(), 0)
