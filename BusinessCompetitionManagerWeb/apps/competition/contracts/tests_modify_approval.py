"""合同修改：申请方提交的最终内容必须经超级管理员审核后才落账。"""

from unittest import mock

from django.contrib.auth import get_user_model

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.industries.models import IndustryField
from apps.competition.contracts import engine
from apps.competition.contracts.models import (
    Contract, ContractFieldEffect, ContractModRequest,
)
from apps.competition.contracts.presenters import _contract_data
from plugins_runtime.api import Effect
from apps.common.testing import CompetitionTestCase

User = get_user_model()

class _FakeModule:
    PARTY_ROLES = [{'role': 'buyer'}]
    INPUT_SCHEMA = [{'key': 'amount', 'label': '金额', 'type': 'NUMBER'}]

    @staticmethod
    def check(context):
        return []

    @staticmethod
    def apply(context):
        return [Effect(company='buyer', field='cash', op='ADD', value=5)]

class ModifyContentApprovalTests(CompetitionTestCase):
    competition_name = '修改审批测试赛'
    competition_code = 'MODA'

    def setUp(self):
        super().setUp()
        self.reviewer = User.objects.create_superuser(
            'mod_reviewer', 'mod_reviewer@example.com', 'ReviewerPass123')
        self.company = Company.objects.create(name='修改审批公司')
        IndustryField.objects.create(field_key='cash', name='现金', field_type='NUMBER', data_table='ENTITY')
        self.contract = Contract.objects.create(
            contract_type_key='purchase', name='待修改合同',
            status=Contract.Status.POSTED,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={'amount': 1}, unified_number='MODA-FY0-00001', round_no=1,
            created_by=self.reviewer.id,
        )
        engine.request_modify(self.contract, user=self.reviewer, reason='调整数量')
        engine.review_modify(self.contract, user=self.reviewer, approve=True)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, Contract.Status.MOD_EDITING)

    def tearDown(self):
        ctx.clear_request_context()

    def _stage(self, amount=2):
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.submit_changes(
                self.contract, user=self.reviewer, inputs={'amount': amount})
        self.contract.refresh_from_db()

    def test_old_decision_cannot_approve_resubmitted_content(self):
        self._stage(2)
        stale = self.contract.action_version
        engine.review_modify(self.contract, user=self.reviewer, approve=False, expected_version=stale)
        self._stage(3)
        with self.assertRaises(engine.ContractConflict):
            engine.review_modify(self.contract, user=self.reviewer, approve=True, expected_version=stale)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, Contract.Status.MOD_REVIEWING)
        self.assertEqual(self.contract.inputs, {'amount': 1})
        self.assertFalse(self.contract.effects.exists())

    def test_submit_waits_for_review_and_does_not_apply(self):
        self._stage()
        mod = ContractModRequest.objects.get(contract=self.contract)
        self.assertEqual(self.contract.status, Contract.Status.MOD_REVIEWING)
        self.assertEqual(mod.status, ContractModRequest.Status.SUBMITTED)
        self.assertEqual(mod.proposed_inputs, {'amount': 2})
        self.assertIsNotNone(mod.submitted_at)
        self.assertEqual(self.contract.inputs, {'amount': 1})
        self.assertEqual(self.contract.round_no, 1)
        self.assertFalse(ContractFieldEffect.objects.filter(contract=self.contract).exists())

    def test_withdraw_releases_freeze_and_preserves_current_version(self):
        self._stage()
        engine.withdraw_request(self.contract, user=self.reviewer, expected_version=self.contract.action_version)
        self.assertEqual(self.contract.status, Contract.Status.POSTED)
        self.assertEqual(self.contract.inputs, {'amount': 1})
        self.assertFalse(self.contract.freezes.filter(unfrozen_at=None).exists())

    def test_rejection_during_signing_preserves_active_version(self):
        self._stage()
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.review_modify(self.contract, user=self.reviewer, approve=True)
        engine.reject_party(self.contract, user=self.reviewer, reason='不接受')
        self.assertEqual(self.contract.status, Contract.Status.POSTED)
        self.assertEqual(self.contract.inputs, {'amount': 1})
        self.assertEqual(self.contract.round_no, 1)
        self.assertFalse(self.contract.freezes.filter(unfrozen_at=None).exists())

    def test_new_parties_sign_in_sequence_and_last_failure_is_atomic(self):
        from apps.global_.memberships.models import CompetitionMembership
        from rest_framework.test import APIClient
        new = Company.objects.create(name='新供货方')
        operator = User.objects.create_user(username='new_mgr', email='new_mgr@example.test')
        CompetitionMembership.objects.create(
            user=operator, competition=self.competition, identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[new.pk])
        parties = [{'role': 'buyer', 'companyId': self.company.pk},
                   {'role': 'seller', 'companyId': new.pk, 'confirmedBy': '错误签署人'}]
        with mock.patch.object(_FakeModule, 'PARTY_ROLES', [{'role': 'buyer'}, {'role': 'seller'}]), \
                mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.submit_changes(self.contract, user=self.reviewer, parties=parties)
            engine.review_modify(self.contract, user=self.reviewer, approve=True)
            with self.assertRaises(engine.ContractPermissionError):
                engine.confirm_party(self.contract, user=operator)
            with self.assertRaises(engine.ContractPermissionError):
                engine.reject_party(self.contract, user=operator)
            engine.confirm_party(self.contract, user=self.reviewer)
            self.assertEqual(len(self.contract.parties), 1)
            self.assertEqual(self.contract.status, 'MOD_SIGNING')
            with mock.patch.object(_FakeModule, 'check', return_value=['资金不足']):
                with self.assertRaises(engine.CheckFailedError):
                    engine.confirm_party(self.contract, user=operator)
            self.contract.refresh_from_db()
            self.assertEqual(self.contract.confirmations.count(), 1)
            self.assertEqual(self.contract.pending_party_index, 1)
            self.assertEqual(self.contract.round_no, 1)
            failed = self.contract.checks.get(checkpoint='RECHECK', passed=False)
            self.assertEqual(failed.round_no, self.contract.round_no)
            self.assertEqual(failed.problems, ['资金不足'])
            client = APIClient(HTTP_HOST='127.0.0.1')
            client.force_authenticate(operator)
            url = f'/api/competitions/{self.cid}/contracts/{self.contract.id}'
            response = client.get(url)
            self.assertEqual(response.status_code, 200, response.content)
            body = response.json()
            self.assertNotIn('confirmedBy', body['pendingModification']['proposedParties'][1])
            response = client.post(url + '/confirm', {'actionVersion': body['actionVersion']}, format='json')
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()['status'], 'POSTED')
            self.assertEqual(response.json()['parties'][1]['confirmedBy'], 'new_mgr')

    def test_approval_applies_final_content(self):
        self._stage()
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.review_modify(
                self.contract, user=self.reviewer, approve=True, note='内容无误')
            self.assertEqual(self.contract.status, Contract.Status.MOD_SIGNING)
            self.assertEqual(self.contract.inputs, {'amount': 1})
            engine.confirm_party(self.contract, user=self.reviewer)
            self.assertEqual(list(self.contract.versions.values_list('round_no', flat=True)), [2, 1])
        self.contract.refresh_from_db()
        mod = ContractModRequest.objects.get(contract=self.contract)
        self.assertEqual(self.contract.status, Contract.Status.POSTED)
        self.assertEqual(self.contract.inputs, {'amount': 2})
        self.assertEqual(self.contract.round_no, 2)
        self.assertEqual(mod.status, ContractModRequest.Status.APPROVED)
        self.assertEqual(mod.content_reviewed_by, self.reviewer.id)
        self.assertEqual(mod.content_review_note, '内容无误')
        self.assertTrue(ContractFieldEffect.objects.filter(contract=self.contract).exists())

    def test_content_rejection_returns_to_editing_without_applying(self):
        self._stage()
        engine.review_modify(
            self.contract, user=self.reviewer, approve=False, note='金额不对')
        self.contract.refresh_from_db()
        mod = ContractModRequest.objects.get(contract=self.contract)
        self.assertEqual(self.contract.status, Contract.Status.MOD_EDITING)
        self.assertEqual(mod.status, ContractModRequest.Status.EDITING)
        self.assertEqual(mod.content_review_note, '金额不对')
        self.assertEqual(self.contract.inputs, {'amount': 1})
        self.assertEqual(self.contract.round_no, 1)
        self.assertFalse(ContractFieldEffect.objects.filter(contract=self.contract).exists())

    def test_request_stage_cannot_be_skipped_by_calling_review_in_editing(self):
        with self.assertRaises(engine.ContractError):
            engine.review_modify(self.contract, user=self.reviewer, approve=True)

    def test_detail_payload_exposes_pending_content(self):
        self._stage()
        data = _contract_data(self.contract, viewer=self.reviewer)
        pending = data['pendingModification']
        self.assertEqual(pending['status'], ContractModRequest.Status.SUBMITTED)
        self.assertEqual(pending['proposedInputs'], {'amount': 2})
