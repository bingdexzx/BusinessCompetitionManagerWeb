"""SDK 静态校验的安全性回归测试。"""

import unittest
from pathlib import Path
import sys

SDK_DIR = Path(__file__).resolve().parents[1]
if str(SDK_DIR) not in sys.path:
    sys.path.insert(0, str(SDK_DIR))

from bcm_plugin_sdk import validate_source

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
