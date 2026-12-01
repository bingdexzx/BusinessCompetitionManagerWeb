"""M1 单测：AST 护栏、插件接口校验、表格解析（§5.4、§8、《比赛包格式规范》）。"""

from django.test import SimpleTestCase

from apps.global_.packages import parsers
from plugins_runtime import ast_guard, loader


class AstGuardTests(SimpleTestCase):
    def test_clean_plugin_passes(self):
        src = (
            'CONTRACT_KEY = "x"\n'
            'def check(ctx):\n'
            '    return [str(ctx.input("a"))]\n'
        )
        self.assertEqual(ast_guard.scan(src), [])

    def test_banned_module_import(self):
        problems = ast_guard.scan('import os\n')
        self.assertTrue(any('禁止导入模块' in p for p in problems))

    def test_banned_call(self):
        problems = ast_guard.scan('def f():\n    return eval("1")\n')
        self.assertTrue(any('eval' in p for p in problems))

    def test_banned_attr(self):
        problems = ast_guard.scan('import subprocess\nsubprocess.run([])\n')
        self.assertTrue(problems)


class PluginValidationTests(SimpleTestCase):
    def test_contract_plugin_missing_elements(self):
        class M:
            CONTRACT_KEY = 'x'
        problems = loader.validate_contract_plugin(M())
        self.assertTrue(any('CONTRACT_NAME' in p for p in problems))
        self.assertTrue(any('check' in p for p in problems))

    def test_industry_plugin_bad_table(self):
        class M:
            INDUSTRY_KEY = 'x'
            INDUSTRY_NAME = 'X'
            FIELDS = [{'key': 'a', 'table': 'wrong'}]
        problems = loader.validate_industry_plugin(M())
        self.assertTrue(any('table' in p for p in problems))
