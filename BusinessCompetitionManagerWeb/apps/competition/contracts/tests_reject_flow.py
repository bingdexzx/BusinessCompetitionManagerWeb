"""拒绝确认与草稿编辑：待确认合同由管理员拒绝 → 退回草稿，可改后重提。"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.teams.models import Team
from apps.common.testing import CompetitionTestCase

ALIAS = 'comp_unittest'

User = get_user_model()

class _FakeModule:
    PARTY_ROLES = [{'role': 'buyer'}, {'role': 'seller'}]
    INPUT_SCHEMA = [{'key': 'quantity', 'label': '数量', 'type': 'NUMBER'}]

class RejectFlowTests(CompetitionTestCase):
    competition_name = '拒绝确认测试赛'
    competition_code = 'REJ'

    def setUp(self):
        super().setUp()

        self.buyer = Company.objects.create(name='买方公司')
        self.seller = Company.objects.create(name='卖方公司')
        self.buyer_manager = self._manager('rej_buyer', self.buyer)
        self.buyer_player = self._player('rej_player', self.buyer)
        self.outsider = User.objects.create_user(
            username='rej_outsider', password='x' * 12, email='rej_outsider@test.local')

        self.contract = Contract.objects.create(
            contract_type_key='purchase', name='拒绝测试合同',
            status=Contract.Status.PENDING_PARTY,
            parties=[
                {'role': 'buyer', 'companyId': self.buyer.id, 'confirmOrder': 0,
                 'confirmAt': timezone.now().isoformat(), 'confirmedBy': 'rej_buyer'},
                {'role': 'seller', 'companyId': self.seller.id, 'confirmOrder': 1},
            ],
            inputs={'quantity': 3}, unified_number='', round_no=0,
            created_by=self.buyer_manager.id,
        )

    def test_resubmit_without_edit_clears_previous_rejection(self):
        engine.reject_party(self.contract, user=self.buyer_manager, reason='待核对')
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule), \
                mock.patch.object(engine, 'run_check_ex', return_value=([], {})):
            engine.submit_contract(self.contract, user=self.buyer_manager)
        self.assertNotIn('rejectedAt', self.contract.parties[0])
        self.assertNotIn('rejectReason', self.contract.parties[0])

    def _manager(self, username, company):
        """比赛管理员（所辖该公司）：合同写操作只允许管理员。"""
        user = User.objects.create_user(
            username=username, password='x' * 12, email=f'{username}@test.local')
        CompetitionMembership.objects.create(
            user=user, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[company.id])
        return user

    def _player(self, username, company):
        """参赛代表（该公司队长）：只读，不能操作合同。"""
        user = User.objects.create_user(
            username=username, password='x' * 12, email=f'{username}@test.local')
        CompetitionMembership.objects.create(
            user=user, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)
        Team.objects.create(
            name=f'{username}队', competition=self.competition,
            captain=user, company_id=company.id)
        return user

    def test_create_requires_at_least_one_managed_company(self):
        client = APIClient(HTTP_HOST='127.0.0.1')
        client.force_authenticate(self.buyer_manager)
        url = f'/api/competitions/{self.cid}/contracts'
        payload = {'contractTypeKey': 'purchase', 'inputs': {'quantity': 1},
                   'parties': [{'role': 'buyer', 'companyId': self.seller.pk},
                               {'role': 'seller', 'companyId': self.seller.pk}]}
        self.assertEqual(client.post(url, payload, format='json').status_code, 403)
        payload['parties'][0]['companyId'] = self.buyer.pk
        with mock.patch.object(engine, 'load_contract_module_simple', return_value=_FakeModule), \
                mock.patch.object(engine, 'run_check_ex', return_value=([], {})):
            response = client.post(url, payload, format='json')
            self.assertEqual(response.status_code, 201, response.content)

    def test_only_current_party_can_reject(self):
        from .permissions import available_actions
        seller = self._manager('rej_seller', self.seller)
        self.assertNotIn('reject', available_actions(self.contract, seller))
        with self.assertRaises(engine.ContractPermissionError):
            engine.reject_party(self.contract, user=seller)
        self.contract.pending_party_index = 1
        self.contract.save(update_fields=['pending_party_index'])
        with self.assertRaises(engine.ContractPermissionError):
            engine.reject_party(self.contract, user=self.buyer_manager)
        CompetitionMembership.objects.filter(user=seller).update(
            managed_companies=[self.buyer.pk, self.seller.pk])
        engine.reject_party(self.contract, user=seller)
        self.assertNotIn('rejectedBy', self.contract.parties[0])
        self.assertEqual(self.contract.parties[1]['rejectedBy'], seller.username)

    def test_reject_returns_to_draft_and_clears_chain(self):
        engine.reject_party(self.contract, user=self.buyer_manager, reason='价格不对')
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, Contract.Status.DRAFT)
        self.assertEqual(self.contract.pending_party_index, 0)
        buyer = next(p for p in self.contract.parties if p['role'] == 'buyer')
        self.assertNotIn('confirmAt', buyer)
        self.assertNotIn('confirmedBy', buyer)
        self.assertEqual(buyer['rejectedBy'], 'rej_buyer')
        self.assertEqual(buyer['rejectReason'], '价格不对')
        self.assertTrue(buyer['rejectedAt'])

    def test_reject_requires_pending_party_status(self):
        self.contract.status = Contract.Status.DRAFT
        self.contract.save(update_fields=['status'])
        with self.assertRaises(engine.ContractError):
            engine.reject_party(self.contract, user=self.buyer_manager)

    def test_reject_rejected_for_outsider(self):
        with self.assertRaises(engine.ContractPermissionError):
            engine.reject_party(self.contract, user=self.outsider)

    def test_player_captain_cannot_reject_contract(self):
        """参赛代表（即使本队队长）只读，不能拒绝合同。"""
        with self.assertRaises(engine.ContractPermissionError):
            engine.reject_party(self.contract, user=self.buyer_player)

    def test_player_captain_cannot_confirm_via_api(self):
        client = APIClient()
        client.force_authenticate(self.buyer_player)
        ctx.set_competition_context(self.cid, ALIAS)
        response = client.post(
            f'/api/competitions/{self.cid}/contracts/{self.contract.id}/confirm',
            {}, format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 403, response.content)

    def test_draft_can_be_edited_after_reject(self):
        engine.reject_party(self.contract, user=self.buyer_manager, reason='数量要改')
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.update_draft(self.contract, user=self.buyer_manager,
                                inputs={'quantity': 8})
            self.contract.refresh_from_db()
            self.assertEqual(self.contract.inputs, {'quantity': 8})
            buyer = next(p for p in self.contract.parties if p['role'] == 'buyer')
            self.assertNotIn('rejectedBy', buyer)

            with self.assertRaises(engine.ContractError):
                engine.update_draft(self.contract, user=self.buyer_manager, inputs={})

    def test_draft_edit_only_for_draft(self):
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            with self.assertRaises(engine.ContractError):
                engine.update_draft(self.contract, user=self.buyer_manager,
                                    inputs={'quantity': 1})

    def test_pending_party_contract_can_be_deleted(self):
        root = User.objects.create_user(
            username='rej_root', password='x' * 12, email='rej_root@test.local',
            is_superuser=True)
        client = APIClient()
        client.force_authenticate(root)
        ctx.set_competition_context(self.cid, ALIAS)
        response = client.delete(
            f'/api/competitions/{self.cid}/contracts/{self.contract.id}',
            QUERY_STRING='actionVersion=' + self.contract.action_version.replace('+', '%2B'),
            HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content)
        ctx.set_competition_context(self.cid, ALIAS)
        self.contract.refresh_from_db()
        self.assertIsNotNone(self.contract.deleted_at)
