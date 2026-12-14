"""财年备份接口：任何成员只能看到自己可见公司的快照。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fiscal.models import FiscalYear, FiscalYearBackup
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.teams.models import Team, TeamMember
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_fiscal_api'
register_competition_db(ALIAS)

User = get_user_model()


class FiscalBackupAuthzTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='财年备份权限赛', code='FYAPI', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.player = User.objects.create_user(
            'fy_player', 'fy_player@example.com', 'FiscalPlayerPass123')
        self.outsider = User.objects.create_user(
            'fy_outsider', 'fy_outsider@example.com', 'FiscalOutsiderPass123')
        CompetitionMembership.objects.create(
            user=self.player, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER)
        self.own = Company.objects.create(name='本队公司')
        self.other = Company.objects.create(name='别家公司')
        team = Team.objects.create(
            competition=self.competition, name='财年国家队',
            captain=self.player, company_id=self.own.id)
        TeamMember.objects.create(
            team=team, user=self.player, role=TeamMember.Role.CAPTAIN)
        self.fiscal_year = FiscalYear.objects.create(year=0)
        FiscalYearBackup.objects.create(
            fiscal_year=self.fiscal_year, company=self.own,
            snapshot={'entity': {'cash': 100}})
        FiscalYearBackup.objects.create(
            fiscal_year=self.fiscal_year, company=self.other,
            snapshot={'entity': {'cash': 999}})
        self.url = (
            f'/api/competitions/{self.competition.pk}'
            f'/fiscal-years/{self.fiscal_year.pk}/backups')
        self.client = APIClient()

    def tearDown(self):
        ctx.clear_request_context()

    def test_player_sees_only_own_team_company_snapshot(self):
        self.client.force_authenticate(self.player)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.json()
        self.assertEqual([row['companyId'] for row in rows], [self.own.id])
        self.assertEqual(rows[0]['snapshot']['entity']['cash'], 100)

    def test_outsider_cannot_read_fiscal_backups(self):
        self.client.force_authenticate(self.outsider)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 403, resp.content)
