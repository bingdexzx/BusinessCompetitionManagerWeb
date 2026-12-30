"""队伍分配公司测试。

管理员（系统超级管理员）选产业 + 填公司名称 → 分配公司；分配后**参赛代表只读、管理员管理**
（apps.common.authority）。多库约定：比赛域模型走 comp_<id>，比赛库 alias 在导入期注册。
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.common.authority import can_act_for_company, can_view_company
from apps.competition.companies.models import Company
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.packages.models import Package, PackagePlugin
from apps.global_.plugins.models import PluginRegistry
from apps.global_.teams.models import Team, TeamJoinCode, TeamMember
from apps.common.testing import CompetitionTestCase

ALIAS = 'comp_unittest'

User = get_user_model()

class TeamCompanyAssignTests(CompetitionTestCase):
    competition_name = '分配公司测试赛'
    competition_code = 'ASSIGN'

    def setUp(self):
        super().setUp()
        ctx.set_competition_context(self.cid, ALIAS)

        self.manager = User.objects.create_user(
            username='assigner', password='x' * 12, email='assigner@test.local',
            is_superuser=True)
        CompetitionMembership.objects.create(
            user=self.manager, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN)
        self.captain = User.objects.create_user(
            username='tcap', password='x' * 12, email='tcap@test.local')
        self.mate = User.objects.create_user(
            username='tmate', password='x' * 12, email='tmate@test.local')
        for user in (self.captain, self.mate):
            CompetitionMembership.objects.create(
                user=user, competition=self.competition,
                identity=CompetitionMembership.Identity.PLAYER)

        self.team = Team.objects.create(
            competition=self.competition, name='甲队', captain=self.captain,
            industry_choice=['industry1'])
        TeamMember.objects.create(team=self.team, user=self.captain,
                                  role=TeamMember.Role.CAPTAIN)
        TeamMember.objects.create(team=self.team, user=self.mate,
                                  role=TeamMember.Role.MEMBER)

        # 已导入的产业插件（industry1）：分配公司只允许选已导入的产业
        registry = PluginRegistry.objects.create(
            kind='INDUSTRY', key='industry1', name='产业1', version='1.0.0',
            sha256='a' * 64, file_name='industry_industry1.py',
            file_path='plugins/industry1/1.0.0/industry_industry1.py')
        package = Package.objects.create(
            competition=self.competition, file_name='p.zip', file_path='packages/p.zip',
            sha256='b' * 64, status=Package.Status.SUCCESS)
        PackagePlugin.objects.create(
            package=package, plugin=registry, kind='INDUSTRY', key='industry1', version='1.0.0')

        # 字段定义通常由比赛包导入（apply_industry_fields）落库；测试里直接建一条
        IndustryField.objects.create(
            field_key='yinhangzhanghu', name='银行账户',
            field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY)

        self.client = APIClient()
        self.client.force_authenticate(self.manager)
        # 测试注册表不含真实插件文件，仅替换文件加载，保留初始化流程。
        self.module_loader = self.enterContext(mock.patch(
            'apps.competition.industries.services.get_industry_module'))
        self.module_loader.return_value.initial_values.return_value = {}

    # ------------------------------------------------------------ 工具

    def _url(self, suffix: str) -> str:
        return f'/api/competitions/{self.cid}{suffix}'

    def _assign(self, **payload):
        body = {'industryKey': 'industry1', 'companyName': '产业一号公司'}
        body.update(payload)
        return self.client.post(self._url(f'/teams/{self.team.id}/company'),
                                body, format='json')

    def _company(self, pk):
        ctx.set_competition_context(self.cid, ALIAS)
        return Company.objects.filter(pk=pk).first()

    # ------------------------------------------------------------ 分配

    def test_plugin_failure_does_not_assign_empty_company(self):
        self.module_loader.return_value.initial_values.side_effect = ValueError('bad plugin')
        response = self._assign()
        self.assertEqual(response.status_code, 400)
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertFalse(Company.objects.filter(team_id=self.team.pk).exists())
        self.team.refresh_from_db()
        self.assertFalse(self.team.industry_final)

    def test_initialization_failure_rolls_back_both_databases(self):
        with mock.patch('apps.competition.industries.services.initialize_company_values',
                        side_effect=RuntimeError('init failed')):
            with self.assertRaisesRegex(RuntimeError, 'init failed'):
                self._assign()
        ctx.set_competition_context(self.cid, ALIAS)
        self.team.refresh_from_db()
        self.assertFalse(self.team.industry_final)
        self.assertIsNone(self.team.company_id)
        self.assertFalse(Company.objects.filter(team_id=self.team.pk).exists())
        self.assertEqual(self._assign().status_code, 200)

    def test_link_failure_rolls_back_company(self):
        original = Team.save

        def fail_link(team, *args, **kwargs):
            if team.company_id:
                raise RuntimeError('link failed')
            return original(team, *args, **kwargs)

        with mock.patch.object(Team, 'save', fail_link):
            with self.assertRaisesRegex(RuntimeError, 'link failed'):
                self._assign()
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertFalse(Company.objects.filter(team_id=self.team.pk).exists())
        self.assertEqual(self._assign().status_code, 200)

    def test_retry_recovers_unlinked_company(self):
        existing = Company.objects.create(name='未关联', team_id=self.team.pk, industry_key='industry1')
        response = self._assign()
        self.assertEqual(response.json()['companyId'], existing.id)
        self.team.refresh_from_db()
        self.assertEqual(self.team.company_id, existing.id)

    def test_assign_creates_company_with_given_name(self):
        resp = self._assign()
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body['companyName'], '产业一号公司')
        self.assertEqual(body['industryFinal'], 'industry1')
        self.assertIsNotNone(body['companyId'])

        company = self._company(body['companyId'])
        self.assertEqual(company.name, '产业一号公司')  # 用输入的公司名，不是队伍名
        self.assertEqual(company.industry_key, 'industry1')
        self.assertEqual(company.team_id, self.team.id)  # 一队一公司

        self.team.refresh_from_db()
        self.assertEqual(self.team.company_id, company.id)
        self.assertEqual(self.team.industry_final, 'industry1')

    def test_assign_puts_finance_initial_values_in_open_fiscal_year(self):
        FiscalYear.objects.create(year=0)
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.FINANCE)
        initial = {'cash': 500, 'yinhangzhanghu': 7}
        with mock.patch(
                'apps.competition.industries.services.industry_initial_values',
                return_value=initial):
            resp = self._assign()
        self.assertEqual(resp.status_code, 200, resp.content)
        company_id = resp.json()['companyId']
        ctx.set_competition_context(self.cid, ALIAS)
        finance_row = CompanyFieldValue.objects.get(
            company_id=company_id, field_key='cash', fiscal_year__status='OPEN')
        self.assertEqual(finance_row.value, 500)
        entity_row = CompanyFieldValue.objects.get(
            company_id=company_id, field_key='yinhangzhanghu',
            fiscal_year__isnull=True)
        self.assertEqual(entity_row.value, 7)

    def test_assign_requires_industry_and_company_name(self):
        self.assertEqual(self._assign(industryKey='').status_code, 400)
        self.assertEqual(self._assign(companyName='   ').status_code, 400)
        self.assertEqual(self._assign(companyName='名' * 121).status_code, 400)
        self.assertEqual(self._assign(industryKey='', companyName='').status_code, 400)
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertEqual(Company.objects.count(), 0)  # 校验失败不建公司

    def test_assign_rejects_unimported_industry(self):
        resp = self._assign(industryKey='auto')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('导入', resp.json()['message'])
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertEqual(Company.objects.count(), 0)

    def test_assign_requires_manager(self):
        self.client.force_authenticate(self.captain)  # 参赛代表不能给自己分配
        self.assertEqual(self._assign().status_code, 403)
        self.client.force_authenticate(self.mate)
        self.assertEqual(self._assign().status_code, 403)
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertEqual(Company.objects.count(), 0)

    def test_reassign_updates_same_company(self):
        first = self._assign().json()
        resp = self._assign(companyName='钢铁二号公司')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['companyId'], first['companyId'])  # 同一公司行
        self.assertEqual(self._company(first['companyId']).name, '钢铁二号公司')
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertEqual(Company.objects.count(), 1)

    # ------------------------------------------------------------ 分配后的权限

    def test_captain_reads_but_cannot_operate(self):
        company_id = self._assign().json()['companyId']
        ctx.set_competition_context(self.cid, ALIAS)
        # 队长：可查看、不可操作（参赛代表只读）
        self.assertTrue(can_view_company(self.captain, company_id, self.cid))
        self.assertFalse(can_act_for_company(self.captain, company_id, self.cid))
        # 队员：可查看、不可操作
        self.assertTrue(can_view_company(self.mate, company_id, self.cid))
        self.assertFalse(can_act_for_company(self.mate, company_id, self.cid))

    def test_member_reads_company_table_but_cannot_edit(self):
        company_id = self._assign().json()['companyId']
        table_url = self._url(f'/companies/{company_id}/tables/entity')
        fields_url = self._url(f'/companies/{company_id}/fields')

        # 队员：可看表格
        self.client.force_authenticate(self.mate)
        self.assertEqual(self.client.get(table_url).status_code, 200)
        # 队员：不能改字段
        resp = self.client.patch(fields_url, {'fieldKey': 'yinhangzhanghu', 'value': 1}, format='json')
        self.assertEqual(resp.status_code, 403)

        # 队长：同样只读，不能改字段
        self.client.force_authenticate(self.captain)
        resp = self.client.patch(fields_url, {'fieldKey': 'yinhangzhanghu', 'value': 1}, format='json')
        self.assertEqual(resp.status_code, 403, resp.content)

        # 系统超管：可改字段
        self.client.force_authenticate(self.manager)
        resp = self.client.patch(fields_url, {'fieldKey': 'yinhangzhanghu', 'value': 1}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_team_list_exposes_company_name(self):
        self._assign()
        resp = self.client.get(self._url('/teams'))
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(t for t in resp.json() if t['id'] == self.team.id)
        self.assertEqual(row['companyName'], '产业一号公司')

    # ------------------------------------------------------------ 产业下拉

    def test_industries_endpoint_lists_imported_ones(self):
        resp = self.client.get(self._url('/industries'))
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.json()
        self.assertEqual([r['key'] for r in rows], ['industry1'])
        self.assertEqual(rows[0]['name'], '产业1')

        # 参赛代表也能读（组队时填产业志愿要用）
        self.client.force_authenticate(self.captain)
        self.assertEqual(self.client.get(self._url('/industries')).status_code, 200)

    def test_industries_endpoint_denies_non_member(self):
        outsider = User.objects.create_user(
            username='outsider', password='x' * 12, email='outsider@test.local')
        self.client.force_authenticate(outsider)
        self.assertEqual(self.client.get(self._url('/industries')).status_code, 403)

class TeamMembershipProvisionTests(CompetitionTestCase):
    """组队前提：**已进入比赛**（有效成员身份）。

    队伍归属于比赛——没加入或被停用都不能建队/进队，也不会被自动补成成员。
    """
    competition_name = '组队准入测试赛'
    competition_code = 'TEAMGATE'

    def setUp(self):
        super().setUp()
        self.client = APIClient()

    def _url(self, suffix: str) -> str:
        return f'/api/competitions/{self.cid}{suffix}'

    def _membership(self, user):
        return CompetitionMembership.objects.filter(
            user=user, competition=self.competition).first()

    def _user(self, name: str):
        return User.objects.create_user(
            username=name, password='x' * 12, email=f'{name}@test.local')

    def test_create_team_requires_joining_competition(self):
        """没进比赛不能建队，且**不会**被自动补成成员。"""
        user = self._user('newbie')
        self.client.force_authenticate(user)
        resp = self.client.post(self._url('/teams'), {'name': '新手队'}, format='json')
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn('请先加入本比赛', resp.json()['message'])
        self.assertFalse(Team.objects.filter(competition=self.competition).exists())
        self.assertIsNone(self._membership(user))  # 没有产生成员身份

    def test_join_team_requires_joining_competition(self):
        captain = self._user('gatecap')
        CompetitionMembership.objects.create(
            user=captain, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)
        team = Team.objects.create(
            competition=self.competition, name='老队', captain=captain)
        TeamMember.objects.create(team=team, user=captain, role=TeamMember.Role.CAPTAIN)
        TeamJoinCode.objects.create(
            team=team, code='JOINME01', max_uses=1, created_by=captain.id,
            expires_at=timezone.now() + timezone.timedelta(days=1))

        joiner = self._user('joiner')
        self.client.force_authenticate(joiner)
        resp = self.client.post(self._url('/teams/join'), {'code': 'JOINME01'}, format='json')
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn('请先加入本比赛', resp.json()['message'])
        self.assertFalse(team.members.filter(user=joiner).exists())
        self.assertIsNone(self._membership(joiner))

    def test_inactive_membership_cannot_create_team(self):
        user = self._user('disabled')
        CompetitionMembership.objects.create(
            user=user, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER, is_active=False)
        self.client.force_authenticate(user)
        resp = self.client.post(self._url('/teams'), {'name': '被停用队'}, format='json')
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn('停用', resp.json()['message'])
        self.assertFalse(Team.objects.filter(competition=self.competition).exists())

    def test_inactive_membership_cannot_create_join_code(self):
        captain = self._user('disabledcap')
        membership = CompetitionMembership.objects.create(
            user=captain, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)
        team = Team.objects.create(
            competition=self.competition, name='停用队长队', captain=captain)
        membership.is_active = False
        membership.save(update_fields=['is_active'])
        self.client.force_authenticate(captain)
        resp = self.client.post(self._url(f'/teams/{team.id}/join-codes'), {}, format='json')
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn('停用', resp.json()['message'])
        self.assertFalse(TeamJoinCode.objects.filter(team=team).exists())

    def test_joined_player_can_create_team(self):
        player = self._user('player')
        CompetitionMembership.objects.create(
            user=player, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)
        self.client.force_authenticate(player)
        resp = self.client.post(self._url('/teams'), {'name': '参赛队'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        team = Team.objects.get(competition=self.competition, name='参赛队')
        self.assertEqual(team.captain_id, player.id)
        self.assertEqual(self._membership(player).identity, CompetitionMembership.Identity.PLAYER)

    def test_admin_member_can_create_team_without_downgrade(self):
        """管理员已进入比赛时也能建队，身份保持 ADMIN（不被降级成 PLAYER）。"""
        admin = self._user('teamadmin')
        CompetitionMembership.objects.create(
            user=admin, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN)
        self.client.force_authenticate(admin)
        resp = self.client.post(self._url('/teams'), {'name': '管理员队'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(
            self._membership(admin).identity, CompetitionMembership.Identity.ADMIN)
