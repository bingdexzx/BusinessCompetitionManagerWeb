"""合同审计信息可见性：确认时间线 / 检查记录 / 效果审计 / 资金账本链的可见范围。

参赛代表（含队长）完全不可见；管理员按所辖公司可见；系统超级管理员看全部。
"""

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.competition.companies.models import Company
from apps.competition.contracts.models import Contract, ContractFieldEffect
from apps.competition.industries.models import CompanyFieldValue
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.teams.models import Team, TeamMember
from apps.common.testing import CompetitionTestCase

User = get_user_model()

class ContractLedgerPermissionTests(CompetitionTestCase):
    competition_name = '账本权限测试赛'
    competition_code = 'LEDGER'

    def setUp(self):
        super().setUp()
        self.client = APIClient()

        self.company = Company.objects.create(name='账本公司')
        self.contract = Contract.objects.create(
            contract_type_key='PO', name='账本测试合同', status=Contract.Status.DRAFT,
            parties=[{'role': 'BUYER', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='PO-L-FY1-0001', round_no=1, created_by=1)
        ContractFieldEffect.objects.create(
            contract=self.contract, company=self.company, field_key='cash',
            op=ContractFieldEffect.Op.ADD, value_raw=50,
            before_raw=100, after_raw=150, round_no=1)
        CompanyFieldValue.objects.update_or_create(
            company=self.company, field_key='cash', fiscal_year=None,
            defaults={'value': 150, 'version': 1})

    def _url(self) -> str:
        return f'/api/competitions/{self.cid}/contracts/{self.contract.id}/ledger'

    def _user(self, name: str, identity: str | None = None, *, superuser: bool = False):
        user = User.objects.create_user(
            username=name, password='x' * 12, email=f'{name}@test.local')
        if superuser:
            user.is_superuser = True
            user.is_staff = True
            user.save(update_fields=['is_superuser', 'is_staff'])
        if identity:
            CompetitionMembership.objects.create(
                user=user, competition=self.competition, identity=identity)
        return user

    def test_player_cannot_read_ledger(self):
        player = self._user('lg_player', CompetitionMembership.Identity.PLAYER)
        self.client.force_authenticate(player)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn('管理员', resp.json()['message'])

    def test_admin_with_managed_company_can_read_ledger(self):
        admin = self._user('lg_admin', CompetitionMembership.Identity.ADMIN)
        membership = CompetitionMembership.objects.get(user=admin)
        membership.managed_companies = [self.company.id]
        membership.save(update_fields=['managed_companies'])
        self.client.force_authenticate(admin)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn('chains', resp.json())

    def test_ledger_scopes_each_check_by_original_company(self):
        admin = self._user('scoped', CompetitionMembership.Identity.ADMIN)
        CompetitionMembership.objects.filter(user=admin).update(managed_companies=[self.company.pk])
        self.client.force_authenticate(admin)
        self.contract.checks.create(checkpoint='SUBMIT', role_companies={'BUYER': self.company.pk, 'OLD': 999},
                                    basis={'BUYER': {'cash': 100}, 'OLD': {'cash': 999}})
        self.contract.checks.create(checkpoint='CREATE', basis={'BUYER': {'cash': 777}})
        checks = self.client.get(self._url()).json()['checks']
        for field in ('basis', 'replayBasis'):
            self.assertEqual(sum(len(row[field]) for row in checks), 1)
            self.assertTrue(all('OLD' not in row[field] for row in checks))

    def test_system_superuser_can_read_ledger(self):
        root = self._user('lg_root', superuser=True)
        self.client.force_authenticate(root)
        self.assertEqual(self.client.get(self._url()).status_code, 200)

class ContractAuditVisibilityTests(CompetitionTestCase):
    """合同详情：时间线/检查记录按审计可见范围返回；效果审计接口同样按范围过滤。"""
    competition_name = '合同审计可见性赛'
    competition_code = 'CAUDIT'

    def setUp(self):
        super().setUp()
        self.client = APIClient()

        self.company = Company.objects.create(name='审计公司')
        self.contract = Contract.objects.create(
            contract_type_key='PO', name='审计合同', status=Contract.Status.POSTED,
            parties=[{'role': 'BUYER', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={'quantity': 3}, unified_number='PO-A-FY1-0001', round_no=1, created_by=1)
        ContractFieldEffect.objects.create(
            contract=self.contract, company=self.company, field_key='cash',
            op=ContractFieldEffect.Op.ADD, value_raw=50,
            before_raw=100, after_raw=150, round_no=1)
        CompanyFieldValue.objects.update_or_create(
            company=self.company, field_key='cash', fiscal_year=None,
            defaults={'value': 150, 'version': 1})

        self.player = self._user('aud_player', CompetitionMembership.Identity.PLAYER)
        team = Team.objects.create(
            competition=self.competition, name='审计队', captain=self.player,
            company_id=self.company.id)
        TeamMember.objects.create(team=team, user=self.player, role=TeamMember.Role.CAPTAIN)

    def _user(self, name: str, identity: str | None = None, *, superuser: bool = False):
        user = User.objects.create_user(
            username=name, password='x' * 12, email=f'{name}@test.local')
        if superuser:
            user.is_superuser = True
            user.is_staff = True
            user.save(update_fields=['is_superuser', 'is_staff'])
        if identity:
            CompetitionMembership.objects.create(
                user=user, competition=self.competition, identity=identity)
        return user

    def _detail_url(self) -> str:
        return f'/api/competitions/{self.cid}/contracts/{self.contract.id}'

    def _effects_url(self) -> str:
        return f'{self._detail_url()}/effects'

    def test_delta_includes_visible_ids_after_deletion(self):
        from django.utils import timezone
        self.client.force_authenticate(self._user('delta_admin', superuser=True))
        url = f'/api/competitions/{self.cid}/contracts'
        query = {'updatedAfter': '2000-01-01T00:00:00Z'}
        self.assertIn(self.contract.pk, self.client.get(url, query).json()['visibleIds'])
        self.contract.deleted_at = timezone.now()
        self.contract.save(using=self.alias)
        self.assertNotIn(self.contract.pk, self.client.get(url, query).json()['visibleIds'])

    def test_detail_uses_pinned_schema(self):
        from unittest.mock import patch
        self.contract.plugin_version = '1.0.0'
        self.contract.save()
        self.client.force_authenticate(self.player)
        with patch('apps.competition.contracts.services.contract_module_for') as load:
            load.return_value.PARTY_ROLES = [{'role': 'buyer'}]
            load.return_value.INPUT_SCHEMA = [{'key': 'old'}]
            body = self.client.get(self._detail_url()).json()
            load.assert_called_with(self.contract.contract_type_key, '1.0.0')
            self.assertEqual(body['lockedSchema']['inputSchema'], [{'key': 'old'}])

    def test_player_detail_omits_timeline_and_checks(self):
        self.client.force_authenticate(self.player)
        resp = self.client.get(self._detail_url())
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertNotIn('timeline', body)
        self.assertNotIn('checks', body)
        # 合同本身对当事方仍可见（输入项/参与方/状态都在）
        self.assertIn('inputs', body)
        self.assertIn('parties', body)
        self.assertEqual(body['status'], Contract.Status.POSTED)

    def test_super_admin_detail_includes_timeline_and_checks(self):
        comp_admin = self._user('aud_comp', superuser=True)
        self.client.force_authenticate(comp_admin)
        body = self.client.get(self._detail_url()).json()
        self.assertIn('timeline', body)
        self.assertIn('checks', body)

    def test_player_cannot_read_effects(self):
        self.client.force_authenticate(self.player)
        resp = self.client.get(self._effects_url())
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_super_admin_can_read_effects(self):
        comp_admin = self._user('aud_comp2', superuser=True)
        self.client.force_authenticate(comp_admin)
        resp = self.client.get(self._effects_url())
        self.assertEqual(resp.status_code, 200, resp.content)

