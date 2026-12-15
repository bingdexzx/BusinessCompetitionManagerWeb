"""导入失败回滚：插件注册记录与落盘文件。"""

from unittest import mock

from django.test import TestCase

from apps.global_.packages import importer
from apps.global_.plugins.models import PluginRegistry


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
