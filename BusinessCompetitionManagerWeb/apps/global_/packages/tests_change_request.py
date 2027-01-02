"""比赛包直接导入权限与冻结保护。"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.global_.competitions.models import Competition
from apps.global_.packages import importer
from apps.global_.packages.models import Package, PackageChangeRequest
from apps.global_.jobs import services
from apps.global_.jobs.models import BackgroundJob
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_change_test'
register_competition_db(ALIAS)


class PackageDirectImportTests(TestCase):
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

    def _upload(self, background=False):
        file = SimpleUploadedFile('rules.zip', b'PK\x03\x04fake')
        with mock.patch.object(default_storage, 'save', return_value='packages/pending/rules.zip'):
            return self.client.post(
                self.package_url, {'file': file, 'async': background}, format='multipart',
                HTTP_HOST='127.0.0.1')

    def _import(self, **kwargs):
        self.competition.refresh_from_db()
        self.assertTrue(self.competition.rules_frozen)
        return Package.objects.create(competition=self.competition, file_name='rules.zip')

    def test_active_direct_import(self):
        for stage in ('ENROLLING', 'RUNNING', 'SETTLING'):
            self.competition.status = stage
            self.competition.save(update_fields=['status'])
            with mock.patch.object(importer, 'import_package', side_effect=self._import):
                response = self._upload()
            self.assertEqual(response.status_code, 201, response.content)
            self.competition.refresh_from_db()
            self.assertEqual(self.competition.status, stage)
            self.assertFalse(self.competition.rules_frozen)
            self.assertFalse(PackageChangeRequest.objects.exists())

    def test_failed_import_unlocks(self):
        with mock.patch.object(importer, 'import_package',
                               side_effect=importer.ImportFailure({'errors': ['invalid']})):
            self.assertEqual(self._upload().status_code, 422)
        self.competition.refresh_from_db()
        self.assertFalse(self.competition.rules_frozen)

    def test_closed_and_frozen(self):
        self.competition.status = 'CLOSED'
        self.competition.save()
        self.assertEqual(self._upload().status_code, 409)
        self.competition.status = 'RUNNING'
        self.competition.rules_frozen = True
        self.competition.save()
        self.assertEqual(self._upload().status_code, 423)

    def test_only_superuser(self):
        self.admin.is_superuser = False
        self.admin.save()
        for background in (True, False):
            self.assertEqual(self._upload(background).status_code, 403)
        self.assertFalse(BackgroundJob.objects.exists())

    def test_background_rechecks_permissions_and_stage(self):
        for scenario in ('success', 'closed', 'revoked'):
            response = self._upload(True)
            self.assertEqual(response.status_code, 202, response.content)
            job = BackgroundJob.objects.get(pk=response.json()['job']['id'])
            if scenario == 'closed':
                self.competition.status = 'CLOSED'
                self.competition.save()
            if scenario == 'revoked':
                self.admin.is_superuser = False
                self.admin.save()
            with mock.patch.object(default_storage, 'exists', return_value=True), \
                    mock.patch.object(default_storage, 'delete'), \
                    mock.patch.object(importer, 'import_package', side_effect=self._import) as call:
                result = services.run_job(job)
            self.assertEqual(call.called, scenario == 'success')
            self.assertEqual(result.status, 'SUCCESS' if scenario == 'success' else 'FAILED')
            self.competition.status = 'RUNNING'
            self.competition.save(update_fields=['status'])
            self.competition.refresh_from_db()
            self.assertFalse(self.competition.rules_frozen)
