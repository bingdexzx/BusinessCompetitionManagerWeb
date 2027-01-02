"""检查未通过时 API 返回结构化检查结果（details.problems），供前端展示完整问题清单。

message 保持引擎原文（兼容既有断言）；details 只在 CheckFailedError（带检查留痕）时出现。
"""

from unittest import mock

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract, ContractConfirmation, ContractFieldEffect, ContractCheck
from apps.global_.memberships.models import CompetitionMembership
from apps.common.testing import CompetitionTestCase

User = get_user_model()


class _FailingModule:
    PARTY_ROLES = [{'role': 'buyer'}]
    INPUT_SCHEMA = [{'key': 'amount', 'label': '金额', 'type': 'NUMBER'}]

    @staticmethod
    def check(context):
        return ['买方资金不足', '买方信用等级不够']

    @staticmethod
    def apply(context):
        return []


class ContractCheckResponseTests(CompetitionTestCase):
    competition_name = '检查提示测试赛'
    competition_code = 'CHKR'

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='检查公司')
        self.user = User.objects.create_user(
            username='chk_user', password='x' * 12, email='chk@test.local')
        CompetitionMembership.objects.create(
            user=self.user, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[self.company.id])
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _contract(self, **kwargs):
        defaults = dict(
            contract_type_key='purchase', name='检查合同',
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={'amount': 1}, round_no=0, created_by=self.user.id,
        )
        defaults.update(kwargs)
        return Contract.objects.create(**defaults)

    def _post(self, action, contract):
        return self.client.post(
            f'/api/competitions/{self.cid}/contracts/{contract.id}/{action}',
            {'actionVersion': contract.action_version}, format='json', HTTP_HOST='127.0.0.1')

    def test_submit_check_failure_returns_structured_problems(self):
        contract = self._contract(status=Contract.Status.DRAFT)
        with mock.patch.object(engine, 'load_contract_module', return_value=_FailingModule):
            response = self._post('submit', contract)
        self.assertEqual(response.status_code, 400, response.content)
        body = response.json()
        self.assertIn('检查未通过', body['message'])
        details = body['details']
        self.assertEqual(details['kind'], 'contractCheck')
        self.assertEqual(details['checkpoint'], 'SUBMIT')
        self.assertEqual(details['checkpointLabel'], '提交草稿检查')
        self.assertFalse(details['passed'])
        self.assertEqual(details['count'], 2)
        self.assertEqual(details['problems'], ['买方资金不足', '买方信用等级不够'])
        self.assertEqual(details['contractId'], contract.id)

    def test_auto_failure_retains_signature_and_retry_reuses_number(self):
        contract = self._contract(status=Contract.Status.PENDING_PARTY)
        with mock.patch.object(engine, 'load_contract_module', return_value=_FailingModule):
            response = self._post('confirm', contract)
            self.assertEqual(response.status_code, 400, response.content)
            contract.refresh_from_db(using=self.alias)
            self.assertEqual(contract.status, Contract.Status.EXEC_FAILED)
            self.assertFalse(ContractFieldEffect.objects.using(self.alias).filter(contract=contract).exists())
            self.assertEqual(ContractCheck.objects.using(self.alias).filter(
                contract=contract, checkpoint='RECHECK').count(), 1)
            number = contract.unified_number
            self.assertTrue(number)
            url = f'/api/competitions/{self.cid}/contracts/{contract.id}'
            failed = self.client.get(url, HTTP_HOST='127.0.0.1').json()
            self.assertIn('retry', failed['availableActions'])
            self.assertIn('买方资金不足', failed['executionFailure']['detail'])
            self.assertEqual(self._post('retry-execute', contract).status_code, 400)
            with mock.patch.object(_FailingModule, 'check', return_value=[]):
                retry = self._post('retry-execute', contract)
                self.assertEqual(retry.status_code, 200, retry.content)
                self.assertNotIn('retry', retry.json()['availableActions'])
                events = [node['type'] for node in retry.json()['timeline']]
                self.assertIn('CONTRACT_EXEC_FAILED', events)
                self.assertIn('CONTRACT_RETRY_FAILED', events)
                self.assertIn('CONTRACT_RETRY_EXECUTE', events)
                self.assertEqual(self._post('retry-execute', contract).status_code, 409)
        contract.refresh_from_db(using=self.alias)
        self.assertEqual(contract.status, Contract.Status.POSTED)
        self.assertEqual(contract.unified_number, number)
        self.assertEqual(ContractConfirmation.objects.using(self.alias).filter(contract=contract).count(), 1)

    def test_return_edit_and_resign_preserves_number_and_history(self):
        contract = self._contract(status=Contract.Status.PENDING_PARTY)
        contract.refresh_from_db(using=self.alias)
        with mock.patch.object(engine, 'load_contract_module', return_value=_FailingModule):
            self.assertEqual(self._post('confirm', contract).status_code, 400)
            contract.refresh_from_db(using=self.alias)
            original = (contract.unified_number, contract.numbered_at)
            self.assertTrue(original[0])
            response = self._post('return-to-draft', contract)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertIn('CONTRACT_RETURN_DRAFT', [n['type'] for n in response.json()['timeline']])
            self.assertEqual(self._post('return-to-draft', contract).status_code, 409)
            contract.refresh_from_db(using=self.alias)
            self.assertEqual(contract.status, 'DRAFT')
            self.assertEqual(contract.pending_party_index, 0)
            self.assertNotIn('confirmedBy', contract.parties[0])
            self.assertNotIn('confirmAt', contract.parties[0])
            self.assertEqual(self._post('retry-execute', contract).status_code, 400)
            response = self.client.patch(
                f'/api/competitions/{self.cid}/contracts/{contract.pk}',
                {'inputs': {'amount': 2}, 'actionVersion': contract.action_version},
                format='json', HTTP_HOST='127.0.0.1')
            self.assertEqual(response.status_code, 200, response.content)
            with mock.patch.object(_FailingModule, 'check', return_value=[]):
                for action in ('submit', 'confirm'):
                    contract.refresh_from_db(using=self.alias)
                    response = self._post(action, contract)
                    self.assertEqual(response.status_code, 200, response.content)
        contract.refresh_from_db(using=self.alias)
        self.assertEqual(contract.status, 'POSTED')
        self.assertEqual(contract.inputs, {'amount': 2})
        self.assertEqual((contract.unified_number, contract.numbered_at), original)
        self.assertEqual(ContractConfirmation.objects.using(self.alias).filter(contract=contract).count(), 2)
        self.assertEqual(self._post('return-to-draft', contract).status_code, 400)

    def test_return_requires_party(self):
        contract = self._contract(status=Contract.Status.EXEC_FAILED)
        CompetitionMembership.objects.filter(user=self.user).update(managed_companies=[])
        self.assertEqual(self._post('return-to-draft', contract).status_code, 403)

    def test_recheck_failure_labels_recheck_checkpoint(self):
        contract = self._contract(
            status=Contract.Status.EXEC_FAILED, unified_number='CHKR-FY0-00001')
        with mock.patch.object(engine, 'load_contract_module', return_value=_FailingModule):
            response = self._post('retry-execute', contract)
        self.assertEqual(response.status_code, 400, response.content)
        details = response.json()['details']
        self.assertEqual(details['checkpoint'], 'RECHECK')
        self.assertEqual(details['checkpointLabel'], '落账前再次检查')
        self.assertEqual(details['problems'], ['买方资金不足', '买方信用等级不够'])

    def test_plain_contract_error_has_no_check_details(self):
        contract = self._contract(status=Contract.Status.PENDING_PARTY)
        response = self._post('submit', contract)
        self.assertEqual(response.status_code, 400, response.content)
        body = response.json()
        self.assertNotIn('检查未通过', body['message'])
        self.assertFalse(body['details'])
