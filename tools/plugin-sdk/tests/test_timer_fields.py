"""财年定时器字段规格与校验测试。"""

import sys
import unittest
from pathlib import Path

SDK_DIR = Path(__file__).resolve().parents[1]
if str(SDK_DIR) not in sys.path:
    sys.path.insert(0, str(SDK_DIR))

from bcm_plugin_sdk.schema import industry_field  # noqa: E402
from bcm_plugin_sdk.regions import region_field  # noqa: E402
from bcm_plugin_sdk.validate import validate_source  # noqa: E402


def _industry_source(fields: str) -> str:
    return (
        "INDUSTRY_KEY = 'timer_test'\n"
        "INDUSTRY_NAME = '定时器测试'\n"
        f"FIELDS = {fields}\n"
    )


VALID_FIELD = (
    "{'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', 'table': 'entity', "
    "'timerEnabled': True, 'timerTrigger': 'FY_START', 'timerOp': 'SET', "
    "'timerValue': 0}"
)


class TimerFieldSchemaTests(unittest.TestCase):
    def test_timer_op_auto_enables_timer(self):
        field = industry_field(
            'cash', '现金', 'NUMBER', 'finance', timer_op='ADD', timer_value=5)
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerTrigger'], 'FY_START')
        self.assertEqual(field['timerOp'], 'ADD')
        self.assertEqual(field['timerValue'], 5)

    def test_timer_trigger_and_op_are_uppercased(self):
        field = industry_field(
            'labor', '劳动力', timer_trigger='fy_end',
            timer_op='set', timer_value=3)
        self.assertEqual(field['timerTrigger'], 'FY_END')
        self.assertEqual(field['timerOp'], 'SET')

    def test_timer_value_field_auto_enables_timer(self):
        field = industry_field(
            'labor', '劳动力', timer_op='ADD', timer_value_field='cash')
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerValueField'], 'cash')


class TimerFieldValidationTests(unittest.TestCase):
    def test_valid_timer_field_passes(self):
        self.assertEqual(validate_source(_industry_source(f'[{VALID_FIELD}]')), [])

    def test_missing_timer_op_is_reported(self):
        source = _industry_source(
            "[{'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', "
            "'table': 'entity', 'timerEnabled': True, "
            "'timerTrigger': 'FY_START', 'timerValue': 0}]")
        problems = validate_source(source)
        self.assertTrue(any('timerOp' in problem for problem in problems), problems)

    def test_timer_value_type_must_match_field(self):
        source = _industry_source(
            "[{'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', "
            "'table': 'entity', 'timerEnabled': True, "
            "'timerTrigger': 'FY_START', 'timerOp': 'SET', 'timerValue': 'zero'}]")
        problems = validate_source(source)
        self.assertTrue(any('数字' in problem for problem in problems), problems)

    def test_timer_and_formula_cannot_be_combined(self):
        source = _industry_source(
            "[{'key': 'cash', 'name': '现金', 'type': 'NUMBER', "
            "'table': 'finance', 'formula': 'labor * 2', "
            "'timerEnabled': True, 'timerTrigger': 'FY_START', "
            "'timerOp': 'SET', 'timerValue': 0}]")
        problems = validate_source(source)
        self.assertTrue(any('公式' in problem for problem in problems), problems)

    def test_timer_reference_field_options(self):
        source = _industry_source(
            "[{'key': 'cash', 'name': '现金', 'type': 'NUMBER', 'table': 'finance'}, "
            "{'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', 'table': 'entity', "
            "'timerEnabled': True, 'timerTrigger': 'FY_START', 'timerOp': 'SET', "
            "'timerValueField': 'cash'}]")
        self.assertEqual(validate_source(source), [])

        missing = source.replace("'timerValueField': 'cash'",
                                 "'timerValueField': 'no_such_field'")
        problems = validate_source(missing)
        self.assertTrue(any('未定义' in problem for problem in problems), problems)

        mismatch = source.replace("'timerValueField': 'cash'",
                                  "'timerValueField': 'level'").replace(
            "[{'key': 'cash'", "[{'key': 'level', 'name': '等级', 'type': 'TEXT', "
            "'table': 'entity'}, {'key': 'cash'")
        problems = validate_source(mismatch)
        self.assertTrue(any('类型' in problem for problem in problems), problems)


class RegionTimerFieldSchemaTests(unittest.TestCase):
    def test_region_timer_auto_enables(self):
        field = region_field(
            'market_capacity', '市场容量', 'NUMBER',
            timer_op='ADD', timer_value=5, timer_trigger='fy_end')
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerTrigger'], 'FY_END')
        self.assertEqual(field['timerOp'], 'ADD')
        self.assertEqual(field['timerValue'], 5)

    def test_region_timer_value_alone_enables_timer(self):
        field = region_field('level', '等级', 'TEXT', timer_value='一线')
        self.assertTrue(field['timerEnabled'])
        self.assertNotIn('timerOp', field)
        self.assertEqual(field['timerValue'], '一线')

    def test_region_timer_value_field_auto_enables_timer(self):
        field = region_field(
            'copied', '复制', 'NUMBER', timer_op='SET',
            timer_value_field='market_capacity')
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerValueField'], 'market_capacity')


if __name__ == '__main__':
    unittest.main()
