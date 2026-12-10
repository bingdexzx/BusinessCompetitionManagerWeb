"""整站数据迁移：备份包路径/manifest/校验工具。"""

import hashlib
import io
import json
import zipfile
from pathlib import Path

from django.test import SimpleTestCase

from apps.common.testing import temporary_dir
from apps.global_.packages import data_transfer as dt


class SafeZipMemberTests(SimpleTestCase):
    def test_accepts_relative_member(self):
        self.assertEqual(dt.safe_zip_member('db/global.dump', prefix='db/'), 'global.dump')
        self.assertEqual(dt.safe_zip_member('media/uploads/a.png', prefix='media/'),
                         'uploads/a.png')

    def test_rejects_absolute_and_traversal(self):
        for name in ('/etc/passwd', 'db/../secret', 'other/x'):
            with self.subTest(name=name):
                with self.assertRaises(dt.TransferError):
                    dt.safe_zip_member(name, prefix='db/')

    def test_rejects_empty_relative_path(self):
        with self.assertRaises(dt.TransferError):
            dt.safe_zip_member('db/', prefix='db/')


class MediaStatsTests(SimpleTestCase):
    def test_counts_files_and_bytes(self):
        with temporary_dir('media_stats_') as tmp:
            root = Path(tmp)
            (root / 'uploads').mkdir()
            (root / 'uploads/a.txt').write_text('hello', encoding='utf-8')
            (root / 'uploads/b.txt').write_text('world!', encoding='utf-8')
            count, size = dt.media_stats(root)
            self.assertEqual((count, size), (2, 11))
            self.assertEqual(len(list(dt.iter_media_files(root))), 2)

    def test_missing_root(self):
        with temporary_dir('media_stats_') as tmp:
            self.assertEqual(dt.media_stats(Path(tmp) / 'nope'), (0, 0))


class ManifestTests(SimpleTestCase):
    def _zip(self, manifest: dict, dumps: dict[str, bytes]) -> zipfile.ZipFile:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('manifest.json', json.dumps(manifest))
            for name, data in dumps.items():
                archive.writestr(name, data)
        buffer.seek(0)
        return zipfile.ZipFile(buffer)

    def test_read_and_verify_hashes(self):
        data = b'dump-bytes'
        manifest = {
            'format_version': dt.FORMAT_VERSION,
            'global': {'dump': 'db/global.dump',
                       'sha256': hashlib.sha256(data).hexdigest()},
            'competitions': [],
        }
        with self._zip(manifest, {'db/global.dump': data}) as archive:
            loaded = dt.read_manifest(archive)
            self.assertEqual(loaded['format_version'], dt.FORMAT_VERSION)
            self.assertEqual(dt.hashes_match(archive, [loaded['global']]), [])
            manifest['global']['sha256'] = '0' * 64
            archive2 = self._zip(manifest, {'db/global.dump': data})
            with archive2:
                self.assertTrue(dt.hashes_match(archive2, [manifest['global']]))

    def test_rejects_bad_format_version(self):
        with self._zip({'format_version': 999}, {}) as archive:
            with self.assertRaises(dt.TransferError):
                dt.read_manifest(archive)

    def test_rejects_missing_manifest(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('db/global.dump', b'x')
        buffer.seek(0)
        with zipfile.ZipFile(buffer) as archive:
            with self.assertRaises(dt.TransferError):
                dt.read_manifest(archive)
