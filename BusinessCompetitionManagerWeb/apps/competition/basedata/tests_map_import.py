"""地图导入上传：ZIP / .qgz 文件识别（解包与导入逻辑本身另有覆盖）。"""

import io
import zipfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)

IMPORT_TARGET = 'apps.competition.basedata.map_import_qgis.import_qgis_project'


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class MapImportUploadTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            username='map_import_admin', password='x' * 12,
            email='map_import_admin@test.local')
        self.competition = Competition.objects.create(
            name='地图导入测试赛', code='MIMPORT', db_name=ALIAS)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.url = f'/api/competitions/{self.competition.pk}/basedata/map-import'
        self.report = {
            'nodesCreated': 0, 'nodesReused': 0, 'edgesCreated': 0,
            'edgesSkipped': 0, 'regions': 0, 'bounds': [0, 0, 0, 0],
        }

    def _post(self, file: SimpleUploadedFile):
        with mock.patch(IMPORT_TARGET, return_value=self.report) as importer:
            resp = self.client.post(self.url, {'file': file}, format='multipart')
        return resp, importer

    def test_zip_with_qgs_is_accepted(self):
        upload = SimpleUploadedFile(
            'map.zip', _zip_bytes({'map.qgs': b'<qgis/>', 'points.shp': b'x'}),
            content_type='application/zip')
        resp, importer = self._post(upload)
        self.assertEqual(resp.status_code, 201, resp.content)
        importer.assert_called_once()
        self.assertTrue(str(importer.call_args[0][0]).endswith('.qgs'))

    def test_zip_with_qgz_is_accepted(self):
        upload = SimpleUploadedFile(
            'map.zip', _zip_bytes({'project.qgz': b'not-used'}),
            content_type='application/zip')
        resp, importer = self._post(upload)
        self.assertEqual(resp.status_code, 201, resp.content)
        importer.assert_called_once()
        self.assertTrue(str(importer.call_args[0][0]).endswith('.qgz'))

    def test_zip_without_project_is_rejected(self):
        upload = SimpleUploadedFile(
            'map.zip', _zip_bytes({'points.shp': b'x'}),
            content_type='application/zip')
        resp, importer = self._post(upload)
        self.assertEqual(resp.status_code, 400, resp.content)
        importer.assert_not_called()

    def test_other_file_type_is_rejected(self):
        upload = SimpleUploadedFile('map.txt', b'hello', content_type='text/plain')
        resp, importer = self._post(upload)
        self.assertEqual(resp.status_code, 400, resp.content)
        importer.assert_not_called()
