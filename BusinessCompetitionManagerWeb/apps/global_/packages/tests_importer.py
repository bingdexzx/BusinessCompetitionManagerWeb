"""导入报告契约测试：校验报告结构。"""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from django.test import SimpleTestCase

from apps.common.testing import temporary_dir
from apps.global_.packages import importer


class ImporterContractTests(SimpleTestCase):
    def test_manifest_missing_file_reported(self):
        with temporary_dir('importer_') as tmp:
            zip_path = Path(tmp) / 'bad.zip'
            with ZipFile(zip_path, 'w', ZIP_DEFLATED) as zf:
                zf.writestr('manifest.yaml',
                            'packageVersion: "1.0"\nplugins:\n'
                            '  - file: plugins/contract_x.py\n    kind: CONTRACT\n    key: x\n')
            with self.assertRaises(importer.ImportFailure) as cm:
                importer.import_package(
                    competition=None, zip_path=zip_path, file_name='bad.zip', user=None)
            self.assertTrue(any('缺失' in e for e in cm.exception.report['errors']))

    def test_manifest_bad_version(self):
        with temporary_dir('importer_') as tmp:
            zip_path = Path(tmp) / 'bad.zip'
            with ZipFile(zip_path, 'w', ZIP_DEFLATED) as zf:
                zf.writestr('manifest.yaml', 'packageVersion: "2.0"\n')
            with self.assertRaises(importer.ImportFailure) as cm:
                importer.import_package(
                    competition=None, zip_path=zip_path, file_name='bad.zip', user=None)
            self.assertTrue(any('packageVersion' in e for e in cm.exception.report['errors']))

    def test_manifest_plugin_path_escape_reported(self):
        with temporary_dir('importer_') as tmp:
            root = Path(tmp) / 'pkg'
            root.mkdir()
            manifest = {
                'packageVersion': '1.0',
                'plugins': [{'file': '../outside/contract_x.py',
                             'kind': 'CONTRACT', 'key': 'x'}],
            }
            report = {'errors': [], 'warnings': []}
            importer._validate_manifest(manifest, root, report)
            self.assertTrue(any('路径越界' in e for e in report['errors']))
