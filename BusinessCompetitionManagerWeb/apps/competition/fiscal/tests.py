"""财年编排：从第 0 财年开始。"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalYear
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.messages.models import Message, MessageRecipient
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class FiscalYearSequenceTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='财年序列赛', code='FY', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.user = get_user_model().objects.create_user(
            username='fy_admin', password='x' * 12, email='fy_admin@test.local',
            is_superuser=True)

    def tearDown(self):
        ctx.clear_request_context()

    def test_first_year_is_zero_then_increments(self):
        first = fiscal_services.open_fiscal_year(user=self.user)
        self.assertEqual(first.year, 0)
        fiscal_services.close_fiscal_year(user=self.user)

        second = fiscal_services.open_fiscal_year(user=self.user)
        self.assertEqual(second.year, 1)
        self.assertEqual(
            list(FiscalYear.objects.order_by('year').values_list('year', flat=True)),
            [0, 1],
        )


class FiscalYearNoticeTests(TestCase):
    """财年开始/结束给比赛内有效成员发系统通知。"""

    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='财年通知赛', code='FYN', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.user = get_user_model().objects.create_user(
            username='fy_notice_admin', password='x' * 12,
            email='fy_notice_admin@test.local', is_superuser=True)
        self.member = get_user_model().objects.create_user(
            username='fy_notice_member', password='x' * 12,
            email='fy_notice_member@test.local')
        self.inactive = get_user_model().objects.create_user(
            username='fy_notice_inactive', password='x' * 12,
            email='fy_notice_inactive@test.local')
        CompetitionMembership.objects.create(
            user=self.member, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER, is_active=True)
        CompetitionMembership.objects.create(
            user=self.inactive, competition=self.competition,
            identity=CompetitionMembership.Identity.PLAYER, is_active=False)

    def tearDown(self):
        ctx.clear_request_context()

    def _notices(self):
        return Message.objects.using('default').filter(
            kind=Message.Kind.SYSTEM, competition_id=self.cid).order_by('id')

    def test_open_and_close_send_member_notices(self):
        fiscal_services.open_fiscal_year(user=self.user)
        notices = list(self._notices())
        self.assertEqual(len(notices), 1)
        self.assertIn('财年 0 开始', notices[0].title)
        self.assertEqual(notices[0].payload.get('event'), 'FY_START')
        self.assertEqual(
            list(MessageRecipient.objects.using('default')
                 .filter(message=notices[0]).values_list('user_id', flat=True)),
            [self.member.id],
        )

        fiscal_services.close_fiscal_year(user=self.user)
        notices = list(self._notices())
        self.assertEqual(len(notices), 2)
        self.assertIn('财年 0 结束', notices[1].title)
        self.assertEqual(notices[1].payload.get('event'), 'FY_END')
        self.assertEqual(
            list(MessageRecipient.objects.using('default')
                 .filter(message=notices[1]).values_list('user_id', flat=True)),
            [self.member.id],
        )

    def test_no_member_no_notice(self):
        self.inactive.is_active = False
        self.member.is_active = False
        self.member.save(update_fields=['is_active'])
        CompetitionMembership.objects.filter(competition=self.competition).update(is_active=False)
        fiscal_services.open_fiscal_year(user=self.user)
        self.assertFalse(self._notices().exists())
