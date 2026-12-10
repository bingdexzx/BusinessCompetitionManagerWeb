"""进行中比赛的规则变更审批：上传→待审批→批准冻结→拒绝释放。"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.global_.competitions.models import Competition
from apps.global_.packages.models import PackageChangeRequest
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_change_test'
register_competition_db(ALIAS)


class PackageChangeRequestTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='规则变更赛', code='CHG', db_name=ALIAS,
            status=Competition.Status.RUNNING)
        self.admin = get_user_model().objects.create_user(
            username='change_admin', password='x' * 12, is_superuser=True)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.package_url = f'/api/competitions/{self.competition.id}/package'
        self.requests_url = f'/api/competitions/{self.competition.id}/package-requests'

    def _upload(self):
        file = SimpleUploadedFile('rules.zip', b'PK\x03\x04fake')
        with mock.patch.object(default_storage, 'save',
                               return_value='packages/pending/rules.zip'):
            response = self.client.post(
                self.package_url, {'file': file}, format='multipart',
                HTTP_HOST='127.0.0.1')
        return response

    def test_active_competition_upload_creates_pending_request(self):
        response = self._upload()
        self.assertEqual(response.status_code, 202, response.content)
        self.assertEqual(response.json()['request']['status'], 'PENDING')
        self.assertEqual(PackageChangeRequest.objects.count(), 1)

    def test_approve_freezes_competition_and_blocks_other_writes(self):
        response = self._upload()
        request_id = response.json()['request']['id']
        approved = self.client.post(
            f'{self.requests_url}/{request_id}/approve', {'note': '同意'},
            format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(approved.status_code, 202, approved.content)
        self.competition.refresh_from_db()
        self.assertTrue(self.competition.rules_frozen)
        self.assertEqual(PackageChangeRequest.objects.get(pk=request_id).status, 'APPROVED')

        # 非审批接口在冻结窗口内必须 423（中间件在视图前拦截）
        blocked = self.client.post(
            self.package_url, {}, format='multipart', HTTP_HOST='127.0.0.1')
        self.assertEqual(blocked.status_code, 423, blocked.content)

    def test_reject_releases_request(self):
        response = self._upload()
        request_id = response.json()['request']['id']
        with mock.patch.object(default_storage, 'delete') as delete_call:
            rejected = self.client.post(
                f'{self.requests_url}/{request_id}/reject', {'note': '赛后再说'},
                format='json', HTTP_HOST='127.0.0.1')
        self.assertEqual(rejected.status_code, 200, rejected.content)
        change = PackageChangeRequest.objects.get(pk=request_id)
        self.assertEqual(change.status, 'REJECTED')
        self.assertTrue(delete_call.called)
        self.competition.refresh_from_db()
        self.assertFalse(self.competition.rules_frozen)
