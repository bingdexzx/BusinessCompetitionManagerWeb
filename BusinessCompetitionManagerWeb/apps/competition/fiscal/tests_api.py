"""财年备份与字段快照接口。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYear, FiscalYearBackup
from apps.competition.industries.models import IndustryField
from apps.competition.regions.models import Region, RegionField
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


class FiscalFieldSnapshotApiTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='字段快照查询赛', code='FYSNAP', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.superuser = User.objects.create_user(
            'fy_snap_super', 'fy_snap_super@example.com', 'SnapshotSuperPass123',
            is_superuser=True)
        self.member = User.objects.create_user(
            'fy_snap_member', 'fy_snap_member@example.com', 'SnapshotMemberPass123')
        CompetitionMembership.objects.create(
            user=self.member, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN)
        self.company = Company.objects.create(name='快照甲公司')
        self.region = Region.objects.create(name='华东')
        self.fiscal_year = FiscalYear.objects.create(year=1)
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type='NUMBER',
            data_table=IndustryField.DataTable.FINANCE)
        IndustryField.objects.create(
            field_key='labor', name='劳动力', field_type='NUMBER',
            data_table=IndustryField.DataTable.ENTITY)
        RegionField.objects.create(
            field_key='population', name='人口', field_type='NUMBER')
        FiscalFieldSnapshot.objects.create(
            fiscal_year=self.fiscal_year, stage='OPEN',
            scope='COMPANY', company=self.company, field_key='cash', value=100)
        FiscalFieldSnapshot.objects.create(
            fiscal_year=self.fiscal_year, stage='OPEN',
            scope='COMPANY', company=self.company, field_key='labor', value=8)
        FiscalFieldSnapshot.objects.create(
            fiscal_year=self.fiscal_year, stage='OPEN',
            scope='REGION', region=self.region, field_key='population', value=200)
        FiscalFieldSnapshot.objects.create(
            fiscal_year=self.fiscal_year, stage='CLOSE',
            scope='COMPANY', company=self.company, field_key='cash', value=120)
        self.url = (
            f'/api/competitions/{self.competition.pk}'
            f'/fiscal-years/{self.fiscal_year.pk}/field-snapshots')
        self.client = APIClient()

    def tearDown(self):
        ctx.clear_request_context()

    def test_non_superuser_cannot_read_field_snapshots(self):
        self.client.force_authenticate(self.member)
        resp = self.client.get(self.url, {'stage': 'OPEN'})
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_superuser_reads_company_and_region_snapshots(self):
        self.client.force_authenticate(self.superuser)
        resp = self.client.get(self.url, {'stage': 'OPEN'})
        self.assertEqual(resp.status_code, 200, resp.content)
        payload = resp.json()
        self.assertEqual(payload['fiscalYear']['id'], self.fiscal_year.id)
        self.assertEqual(payload['stage'], 'OPEN')
        self.assertEqual(payload['stageLabel'], '财年开始')
        self.assertIsNotNone(payload['capturedAt'])
        company = payload['companies'][0]
        self.assertEqual(company['id'], self.company.id)
        self.assertEqual(company['name'], self.company.name)
        # 公司字段按实体信息表 → 财务报表排列，并带回字段元数据。
        self.assertEqual(
            [(field['key'], field['name'], field['dataTable'])
             for field in company['fields']],
            [('labor', '劳动力', 'ENTITY'), ('cash', '现金', 'FINANCE')],
        )
        self.assertEqual(company['fields'][1]['value'], 100)
        region = payload['regions'][0]
        self.assertEqual(region['id'], self.region.id)
        self.assertEqual(region['fields'][0]['key'], 'population')
        self.assertEqual(region['fields'][0]['name'], '人口')
        self.assertEqual(region['fields'][0]['value'], 200)

    def test_snapshot_stage_filter(self):
        self.client.force_authenticate(self.superuser)
        resp = self.client.get(self.url, {'stage': 'CLOSE'})
        self.assertEqual(resp.status_code, 200, resp.content)
        payload = resp.json()
        self.assertEqual(payload['stageLabel'], '财年结束')
        self.assertEqual(payload['companies'][0]['fields'][0]['value'], 120)
        self.assertEqual(payload['regions'], [])

    def test_invalid_or_missing_stage_is_rejected(self):
        self.client.force_authenticate(self.superuser)
        self.assertEqual(self.client.get(self.url).status_code, 400)
        self.assertEqual(
            self.client.get(self.url, {'stage': 'MIDDLE'}).status_code, 400)
