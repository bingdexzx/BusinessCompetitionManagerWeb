"""比赛生命周期回退/取消：只允许回退到更早状态，并留下状态事件。"""

from django.test import TestCase

from apps.global_.competitions.models import Competition
from apps.global_.competitions import services


class StatusRollbackTests(TestCase):
    def setUp(self):
        self.competition = Competition.objects.create(
            name='回退测试赛', code='RB', db_name='comp_status_test',
            status=Competition.Status.RUNNING)
        self.actor = type('Actor', (), {'id': 7, 'username': 'admin'})()

    def test_rollback_to_earlier_status_writes_event(self):
        competition = services.rollback_competition(
            self.competition, Competition.Status.ENROLLING, actor=self.actor, note='误点开赛')
        self.assertEqual(competition.status, Competition.Status.ENROLLING)
        event = competition.status_events.first()
        self.assertEqual(event.action, 'ROLLBACK')
        self.assertEqual(event.from_status, Competition.Status.RUNNING)
        self.assertEqual(event.to_status, Competition.Status.ENROLLING)
        self.assertEqual(event.actor_username, 'admin')

    def test_cannot_rollback_forward(self):
        with self.assertRaises(ValueError):
            services.rollback_competition(
                self.competition, Competition.Status.SETTLING, actor=self.actor)
        self.competition.refresh_from_db()
        self.assertEqual(self.competition.status, Competition.Status.RUNNING)

    def test_forward_transition_writes_event(self):
        competition = Competition.objects.create(
            name='前向审计赛', code='FWD',
            db_name='comp_status_forward_test',
            status=Competition.Status.PACKAGE_IMPORTED)
        updated = services.transition_competition(
            competition, Competition.Status.ENROLLING,
            actor=self.actor, note='开始报名')
        self.assertEqual(updated.status, Competition.Status.ENROLLING)
        event = updated.status_events.first()
        self.assertEqual(event.action, 'TRANSITION')
        self.assertEqual(event.from_status, Competition.Status.PACKAGE_IMPORTED)
        self.assertEqual(event.to_status, Competition.Status.ENROLLING)
        self.assertEqual(event.note, '开始报名')

    def test_cancel_sets_closed_and_writes_event(self):
        competition = services.cancel_competition(
            self.competition, actor=self.actor, note='场地取消')
        self.assertEqual(competition.status, Competition.Status.CLOSED)
        event = competition.status_events.first()
        self.assertEqual(event.action, 'CANCEL')
        self.assertEqual(event.to_status, Competition.Status.CLOSED)
