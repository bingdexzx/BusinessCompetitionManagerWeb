"""合同修改：申请方提交的最终内容必须经超级管理员审核后才落账。"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import (
    Contract, ContractFieldEffect, ContractModRequest,
)
from apps.competition.contracts.presenters import _contract_data
from apps.global_.competitions.models import Competition
from plugins_runtime.api import Effect
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)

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


class ModifyContentApprovalTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='修改审批测试赛', code='MODA', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.reviewer = User.objects.create_superuser(
            'mod_reviewer', 'mod_reviewer@example.com', 'ReviewerPass123')
        self.company = Company.objects.create(name='修改审批公司')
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

    def test_approval_applies_final_content(self):
        self._stage()
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.review_modify(
                self.contract, user=self.reviewer, approve=True, note='内容无误')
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
