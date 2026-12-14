"""SDK 静态校验的安全性回归测试。"""

import unittest
from pathlib import Path
import sys

SDK_DIR = Path(__file__).resolve().parents[1]
if str(SDK_DIR) not in sys.path:
    sys.path.insert(0, str(SDK_DIR))

from bcm_plugin_sdk.validate import validate_source

HEADER = (
    "CONTRACT_KEY = 'safety_test'\n"
    "CONTRACT_NAME = '校验测试'\n"
    "PARTY_ROLES = [{'role': 'a', 'label': 'A'}]\n"
    "INPUT_SCHEMA = []\n"
)


def _plugin(body: str) -> str:
    return HEADER + body + (
        "\ndef check(ctx):\n    return []\n"
        "def apply(ctx):\n    return []\n"
    )


class ValidateSafetyTests(unittest.TestCase):
    def test_forbidden_imports(self):
        for module in ('io', 'platform', 'inspect', 'tkinter', 'pickle'):
            problems = validate_source(_plugin(f'import {module}\n'))
            self.assertTrue(
                any(module in problem for problem in problems),
                msg=f'{module} 应被禁止：{problems}')

    def test_blacklist_bypass_modules_rejected(self):
        for module in ('asyncio', 'posix', 'nt', 'sqlite3', 'zipfile'):
            problems = validate_source(_plugin(f'import {module}\n'))
            self.assertTrue(
                any(module in problem for problem in problems),
                msg=f'{module} 应被禁止：{problems}')

    def test_allowed_imports(self):
        problems = validate_source(_plugin(
            "import json\n"
            "from math import sqrt\n"
            "from typing import TYPE_CHECKING\n"))
        self.assertEqual(problems, [])

    def test_typing_module_traversal_rejected(self):
        self.assertTrue(validate_source(_plugin('import typing\n')))
        self.assertTrue(validate_source(_plugin('from typing import sys\n')))

    def test_json_internal_module_rejected(self):
        self.assertTrue(validate_source(_plugin(
            "from json import codecs\n")))
        self.assertTrue(validate_source(_plugin(
            "import json\nx = json.codecs\n")))

    def test_sdk_dev_tools_not_importable_in_plugins(self):
        for body in (
            'from bcm_plugin_sdk import runner\n',
            'from bcm_plugin_sdk import validate_source\n',
            'import bcm_plugin_sdk.runner\n',
        ):
            self.assertTrue(validate_source(_plugin(body)), body)
        self.assertEqual(validate_source(_plugin(
            'from bcm_plugin_sdk import ContractContext, number_field\n')), [])

    def test_contract_metadata_matches_loader(self):
        missing_label = (
            "CONTRACT_KEY = 'x'\nCONTRACT_NAME = '测试合同'\n"
            "PARTY_ROLES = [{'role': 'a'}]\nINPUT_SCHEMA = []\n"
        )
        self.assertTrue(any('label' in p for p in validate_source(
            missing_label + "def check(ctx):\n    return []\n"
            "def apply(ctx):\n    return []\n")))
        bad_key = missing_label.replace("'x'", "'bad-key'").replace(
            "'role': 'a'", "'role': 'a', 'label': 'A'")
        self.assertTrue(any('CONTRACT_KEY' in p for p in validate_source(
            bad_key + "def check(ctx):\n    return []\n"
            "def apply(ctx):\n    return []\n")))
        whitespace_name = missing_label.replace("测试合同", "   ").replace(
            "'role': 'a'", "'role': 'a', 'label': 'A'")
        self.assertTrue(any('CONTRACT_NAME' in p for p in validate_source(
            whitespace_name + "def check(ctx):\n    return []\n"
            "def apply(ctx):\n    return []\n")))
        industry = (
            "INDUSTRY_KEY = 'ind'\nINDUSTRY_NAME = '产业'\n"
            "FIELDS = [{'key': 'a', 'type': 'NUMBER', 'table': 'entity'}]\n"
        )
        self.assertTrue(any('name' in p for p in validate_source(industry)))

    def test_builtins_reference_rejected(self):
        problems = validate_source(_plugin(
            "def helper():\n    return __builtins__['open']\n"))
        self.assertTrue(any('__builtins__' in problem for problem in problems))

    def test_builtin_call_rejected(self):
        problems = validate_source(_plugin(
            "def helper():\n    return open('x')\n"))
        self.assertTrue(any('open' in problem for problem in problems))

    def test_dunder_attribute_rejected(self):
        problems = validate_source(_plugin(
            "def helper():\n    return ().__class__\n"))
        self.assertTrue(any('__class__' in problem for problem in problems))

    def test_clean_plugin_still_passes(self):
        problems = validate_source(_plugin(
            "def helper(ctx):\n    return ctx.input('x')\n"))
        self.assertEqual(problems, [])


if __name__ == '__main__':
    unittest.main()
