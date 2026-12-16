"""导入管线原子性测试（拷问决策①）：仪表盘校验与 zip 留存前置到比赛库写入之前。

- 留存顺序：zip 落盘/哈希必须发生在建库与比赛库迁移之前；
- 存储故障（落盘失败）发生在比赛库写入之前 → 不建库、不留半导入数据，报告落 FAILED。
"""

import hashlib
from pathlib import Path
from unittest import mock
from zipfile import ZIP_DEFLATED, ZipFile

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.test import TestCase

from apps.common import context as ctx
from apps.common.testing import temporary_dir
from apps.global_.competitions.models import Competition
from apps.global_.packages import importer
from apps.global_.packages.models import Package
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_import_order'
register_competition_db(ALIAS)

User = get_user_model()

MANIFEST_ONLY = (
    'packageVersion: "1.0"\n'
    'plugins: []\n'
)


def _build_manifest_only_package(root: Path) -> Path:
    manifest = root / 'manifest.yaml'
    manifest.write_text(MANIFEST_ONLY, encoding='utf-8')
    zip_path = root / 'package.zip'
    with ZipFile(zip_path, 'w', ZIP_DEFLATED) as zf:
        zf.write(manifest, manifest.relative_to(root).as_posix())
    return zip_path


class ImportOrderTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='导入顺序测试赛', code='IMPORD', db_name='comp_import_order')
        self.user = User.objects.create_user(
            username='imporder', password='x' * 12, email='imporder@example.com')
        self._tmp_ctx = temporary_dir('pkg_order_')
        self.root = Path(self._tmp_ctx.__enter__())
        self.zip_path = _build_manifest_only_package(self.root)
        self.addCleanup(self._tmp_ctx.__exit__, None, None, None)

    def test_storage_persisted_before_provisioning(self):
        real_storage_save = default_storage.save
        real_provision = importer.provisioning.create_competition_database
        calls = []

        def rec_storage(*args, **kwargs):
            calls.append('storage')
            return real_storage_save(*args, **kwargs)

        def rec_provision(*args, **kwargs):
            calls.append('provision')
            return real_provision(*args, **kwargs)

        with mock.patch.object(default_storage, 'save', side_effect=rec_storage), \
                mock.patch.object(importer.provisioning, 'create_competition_database',
                                  side_effect=rec_provision):
            importer.import_package(
                competition=self.competition, zip_path=str(self.zip_path),
                file_name='order.zip', user=self.user)

        self.assertIn('storage', calls)
        self.assertIn('provision', calls)
        self.assertLess(calls.index('storage'), calls.index('provision'))

        package = Package.objects.get(competition=self.competition)
        self.assertEqual(package.status, Package.Status.SUCCESS)
        self.assertTrue(default_storage.exists(package.file_path))

    def test_storage_failure_before_db_write_leaves_no_database(self):
        real_save = default_storage.save
        real_provision = importer.provisioning.create_competition_database
        state = {'n': 0}
        calls = []

        def flaky_save(*args, **kwargs):
            state['n'] += 1
            if state['n'] == 1:
                raise OSError('disk full')
            return real_save(*args, **kwargs)

        def rec_provision(*args, **kwargs):
            calls.append('provision')
            return real_provision(*args, **kwargs)

        with mock.patch.object(default_storage, 'save', side_effect=flaky_save), \
                mock.patch.object(importer.provisioning, 'create_competition_database',
                                  side_effect=rec_provision):
            with self.assertRaises(OSError):
                importer.import_package(
                    competition=self.competition, zip_path=str(self.zip_path),
                    file_name='flaky.zip', user=self.user)

        # 存储失败发生在建库之前：建库/比赛库迁移未发生、无半导入残留
        self.assertEqual(calls, [])
        package = Package.objects.get(
            competition=self.competition, status=Package.Status.FAILED)
        self.assertEqual((package.import_report or {}).get('fieldMigrations'), [])
