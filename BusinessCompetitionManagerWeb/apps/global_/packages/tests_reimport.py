"""重导入端到端：同一份比赛包导入两次，插件与区域字段按包更新。"""

import hashlib
import json
from pathlib import Path
from unittest import mock
from zipfile import ZIP_DEFLATED, ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.common.testing import temporary_dir
from apps.global_.competitions.models import Competition
from apps.global_.packages import importer
from apps.global_.packages.models import Package
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)

User = get_user_model()

CONTRACT_PLUGIN = '''\
"""测试用采购合同插件。"""

CONTRACT_KEY = "purchase"
CONTRACT_NAME = "采购合同"
NUMBER_PREFIX = "PO"

PARTY_ROLES = [
    {"role": "buyer", "label": "买方"},
    {"role": "seller", "label": "卖方"},
]

INPUT_SCHEMA = [
    {"key": "quantity", "label": "数量", "type": "NUMBER"},
]


def check(ctx):
    return []


def apply(ctx):
    return []
'''


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_package(root: Path) -> Path:
    """生成最小可用比赛包（1 个合同插件 + region-fields.json + manifest.yaml）。"""
    plugins = root / 'plugins'
    plugins.mkdir(parents=True)

    plugin = plugins / 'contract_purchase.py'
    plugin.write_text(CONTRACT_PLUGIN, encoding='utf-8')

    region_fields = root / 'region-fields.json'
    region_fields.write_text(json.dumps({
        'fields': [
            {'key': 'market_capacity', 'name': '市场容量', 'type': 'NUMBER', 'default': 100,
             'timerEnabled': True, 'timerTrigger': 'FY_START',
             'timerOp': 'SET', 'timerValue': 0},
            {'key': 'legacy_metric', 'name': '旧指标', 'type': 'NUMBER', 'default': 1,
             'timerEnabled': True, 'timerTrigger': 'FY_START'},
            {'key': 'copied_capacity', 'name': '复制容量', 'type': 'NUMBER',
             'timerEnabled': True, 'timerTrigger': 'FY_START',
             'timerOp': 'SET', 'timerValueField': 'market_capacity'},
            {'key': 'bad_ref', 'name': '错误引用', 'type': 'NUMBER',
             'timerEnabled': True, 'timerTrigger': 'FY_START',
             'timerOp': 'SET', 'timerValueField': 'no_such_region_field'},
            {'key': 'secret_index', 'name': '隐藏指标', 'type': 'NUMBER',
             'default': 5, 'visible': False},
        ],
    }, ensure_ascii=False), encoding='utf-8')

    manifest = root / 'manifest.yaml'
    manifest.write_text(
        'packageVersion: "1.0"\n'
        'plugins:\n'
        '  - file: plugins/contract_purchase.py\n'
        '    kind: CONTRACT\n'
        '    key: purchase\n'
        '    name: 采购合同\n'
        '    version: 1.0.0\n'
        f'    sha256: {_sha256(plugin)}\n',
        encoding='utf-8',
    )

    zip_path = root / 'package.zip'
    with ZipFile(zip_path, 'w', ZIP_DEFLATED) as zf:
        for file in (manifest, plugin, region_fields):
            zf.write(file, file.relative_to(root).as_posix())
    return zip_path


class PackageReimportTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='重导入测试赛', code='REIMPORT', db_name=ALIAS)
        self.cid = self.competition.pk
        self.user = User.objects.create_user(
            username='pkguser', password='x' * 12, email='pkguser@example.com')
        self._tmp_ctx = temporary_dir('pkg_test_')
        self._tmp = self._tmp_ctx.__enter__()
        self.zip_path = _build_package(self._tmp)

    def tearDown(self):
        ctx.clear_request_context()
        self._tmp_ctx.__exit__(None, None, None)

    def _import(self) -> Package:
        """导入比赛包（替身：建库 + media 落盘）。"""
        with mock.patch.object(
                importer.provisioning, 'database_exists', return_value=True), \
             mock.patch.object(
                importer.provisioning, 'create_competition_database',
                side_effect=importer.provisioning.ensure_competition_db), \
             mock.patch.object(
                importer.default_storage, 'save', return_value='packages/probe.zip'):
            return importer.import_package(
                competition=self.competition, zip_path=str(self.zip_path),
                file_name='package.zip', user=self.user)

    def test_region_fields_imported_with_visibility(self):
        package = self._import()
        report = package.import_report
        self.assertEqual(report['status'], 'SUCCESS', report['errors'])
        self.assertEqual(report['regionFields']['status'], 'OK', report)
        self.assertEqual(report['regionFields']['count'], 5)
        warnings = '\n'.join(report['warnings'])
        self.assertIn('未配置定时操作', warnings)
        self.assertIn('未定义的字段', warnings)

        ctx.set_competition_context(self.cid, ALIAS)
        from apps.competition.regions.models import RegionField

        rows = {field.field_key: field for field in RegionField.objects.all()}
        self.assertEqual(set(rows), {
            'market_capacity', 'legacy_metric', 'copied_capacity', 'bad_ref',
            'secret_index'})
        self.assertTrue(rows['market_capacity'].visible)
        self.assertFalse(rows['secret_index'].visible)
        self.assertEqual(rows['market_capacity'].timer_enabled, True)
        self.assertEqual(rows['market_capacity'].timer_trigger, 'FY_START')
        self.assertEqual(rows['market_capacity'].timer_op, 'SET')
        self.assertEqual(rows['market_capacity'].timer_value, 0)
        self.assertEqual(rows['copied_capacity'].timer_op, 'SET')
        self.assertEqual(rows['copied_capacity'].timer_value_field, 'market_capacity')
        self.assertEqual(rows['legacy_metric'].timer_op, '')

    def test_reimport_applies_package_visibility(self):
        """展示开关以包为准：未写 visible 默认展示，显式 false 保持隐藏。"""
        self._import()
        ctx.set_competition_context(self.cid, ALIAS)
        from apps.competition.regions.models import RegionField

        RegionField.objects.filter(field_key='market_capacity').update(visible=False)
        self._import()
        ctx.set_competition_context(self.cid, ALIAS)
        self.assertTrue(
            RegionField.objects.get(field_key='market_capacity').visible)
        self.assertFalse(
            RegionField.objects.get(field_key='secret_index').visible)
