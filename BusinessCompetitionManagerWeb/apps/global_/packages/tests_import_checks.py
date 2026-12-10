"""导入阶段的新规则：industries!fields 全列对账、失败回滚本次插件注册。"""

from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook

from apps.common.testing import temporary_dir
from apps.global_.packages import importer
from apps.global_.plugins.models import PluginRegistry


class _IndustryModule:
    INDUSTRY_KEY = 'steel'
    FIELDS = [
        {'key': 'cash', 'name': '现金', 'type': 'NUMBER', 'table': 'finance',
         'default': 100, 'formula': '', 'timerEnabled': False},
        {'key': 'rate', 'name': '产能利用率', 'type': 'NUMBER', 'table': 'entity',
         'formula': 'cash / 2', 'timerEnabled': True, 'timerTrigger': 'FY_END'},
    ]


FIELDS_HEADERS = ['industryKey', 'fieldKey', 'name', 'type', 'defaultValue', 'formula',
                  'table', 'isCalculated', 'timerEnabled', 'timerTrigger']


def _write_industries(root: Path, rows) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = 'industries'
    ws.append(['industryKey', 'name', 'pluginFile', 'description'])
    ws.append(['steel', '钢铁产业', 'plugins/industry_steel.py', ''])
    fields = wb.create_sheet('fields')
    fields.append(FIELDS_HEADERS)
    for row in rows:
        fields.append(row)
    wb.save(root / 'industries.xlsx')


def _good_rows():
    return [
        ['steel', 'cash', '现金', 'NUMBER', 100, '', 'finance', 'FALSE', 'FALSE', ''],
        ['steel', 'rate', '产能利用率', 'NUMBER', '', 'cash / 2', 'entity', 'TRUE',
         'TRUE', 'FY_END'],
    ]


class FieldsReconciliationTests(SimpleTestCase):
    def _report(self):
        return {'errors': [], 'warnings': []}

    def _run(self, rows):
        with temporary_dir('reconcile_') as tmp:
            root = Path(tmp)
            _write_industries(root, rows)
            report = self._report()
            importer._import_industries_sheet(
                root, {'steel': {'module': _IndustryModule, 'name': '钢铁产业'}}, report)
            return report

    def test_matching_rows_pass(self):
        report = self._run(_good_rows())
        self.assertEqual(report['errors'], [])

    def test_name_mismatch_is_error(self):
        rows = _good_rows()
        rows[0][2] = '现金余额'
        report = self._run(rows)
        self.assertTrue(any('字段名 与插件不一致' in e for e in report['errors']), report)

    def test_type_mismatch_is_error(self):
        rows = _good_rows()
        rows[0][3] = 'TEXT'
        report = self._run(rows)
        self.assertTrue(any('类型 与插件不一致' in e for e in report['errors']), report)

    def test_table_mismatch_is_error(self):
        rows = _good_rows()
        rows[0][6] = 'entity'
        report = self._run(rows)
        self.assertTrue(any('数据表 与插件不一致' in e for e in report['errors']), report)

    def test_default_value_mismatch_is_error(self):
        rows = _good_rows()
        rows[0][4] = 999
        report = self._run(rows)
        self.assertTrue(any('默认值 与插件不一致' in e for e in report['errors']), report)

    def test_formula_mismatch_is_error(self):
        rows = _good_rows()
        rows[1][5] = 'cash / 3'
        report = self._run(rows)
        self.assertTrue(any('公式 与插件不一致' in e for e in report['errors']), report)

    def test_is_calculated_mismatch_is_error(self):
        rows = _good_rows()
        rows[0][7] = 'TRUE'  # 插件该字段没有公式
        report = self._run(rows)
        self.assertTrue(any('isCalculated 与插件不一致' in e for e in report['errors']), report)

    def test_timer_mismatch_is_error(self):
        rows = _good_rows()
        rows[1][9] = 'FY_START'
        report = self._run(rows)
        self.assertTrue(any('timerTrigger 与插件不一致' in e for e in report['errors']), report)

    def test_missing_field_is_error(self):
        rows = _good_rows()
        rows[1][1] = 'unknown_field'
        report = self._run(rows)
        self.assertTrue(any('在插件 FIELDS 中不存在' in e for e in report['errors']), report)


class PluginRollbackTests(TestCase):
    databases = {'default'}

    def test_rollback_deletes_created_versions_and_files(self):
        registry = PluginRegistry.objects.create(
            kind='INDUSTRY', key='steel', version='1.0.0', sha256='a' * 64,
            name='钢铁产业', file_name='industry_steel.py',
            file_path='plugins/steel/1.0.0/industry_steel.py')
        with mock.patch('django.core.files.storage.default_storage.delete') as delete:
            importer._rollback_plugins(
                {'ids': [registry.pk], 'files': ['plugins/steel/1.0.0/industry_steel.py']})
        self.assertFalse(PluginRegistry.objects.filter(pk=registry.pk).exists())
        delete.assert_called_once_with('plugins/steel/1.0.0/industry_steel.py')

    def test_rollback_ignores_empty_bookkeeping(self):
        importer._rollback_plugins({'ids': [], 'files': []})  # 不抛异常
