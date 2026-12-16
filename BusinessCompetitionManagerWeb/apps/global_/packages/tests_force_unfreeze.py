"""强制解冻接口测试（拷问决策④）：worker 停摆/任务积压导致比赛永久 423 时，
仅系统超级管理员可通过 HTTP 强制解冻：解除规则冻结 + 卡住的导入任务标 FAILED +
关联变更申请标 FAILED + 广播刷新。非系统超管 403，未冻结 409。"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.global_.competitions.models import Competition
from apps.global_.jobs.models import BackgroundJob
from apps.global_.packages.models import PackageChangeRequest
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_change_test'
register_competition_db(ALIAS)


class ForceUnfreezeTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='强制解冻赛', code='FUZ', db_name=ALIAS,
            status=Competition.Status.RUNNING)
        self.superuser = get_user_model().objects.create_user(
            username='fuz_root', password='x' * 12, email='fuz_root@test.local',
            is_superuser=True)
        self.comp_admin = get_user_model().objects.create_user(
            username='fuz_admin', password='x' * 12, email='fuz_admin@test.local',
            is_staff=True)
        self.client = APIClient()
        self.url = f'/api/competitions/{self.competition.id}/package-requests/force-unfreeze'

    def _freeze_with_stuck_job(self):
        self.competition.rules_frozen = True
        self.competition.rules_frozen_at = None
        self.competition.save(update_fields=['rules_frozen', 'rules_frozen_at'])
        change = PackageChangeRequest.objects.create(
            competition=self.competition, file_name='rules.zip',
            file_path='packages/pending/rules.zip', status='APPROVED')
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.PACKAGE_CHANGE_IMPORT,
            competition_id=self.competition.id,
            payload={'requestId': change.id, 'storedPath': 'packages/pending/rules.zip'},
            status=BackgroundJob.Status.PENDING)
        return change, job

    def test_force_unfreeze_releases_frozen_competition_and_fails_jobs(self):
        change, job = self._freeze_with_stuck_job()
        self.client.force_authenticate(self.superuser)
        response = self.client.post(self.url, {'reason': 'worker 宕机'}, format='json',
                                    HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 200, response.content)

        self.competition.refresh_from_db()
        self.assertFalse(self.competition.rules_frozen)
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.FAILED)
        self.assertIn('强制', job.error)
        change.refresh_from_db()
        self.assertEqual(change.status, PackageChangeRequest.Status.FAILED)

    def test_only_system_superuser_allowed(self):
        self._freeze_with_stuck_job()
        self.client.force_authenticate(self.comp_admin)
        response = self.client.post(self.url, {}, format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 403, response.content)
        self.competition.refresh_from_db()
        self.assertTrue(self.competition.rules_frozen)  # 未被解除

    def test_rejects_when_not_frozen(self):
        self.client.force_authenticate(self.superuser)
        response = self.client.post(self.url, {}, format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code, 409, response.content)
