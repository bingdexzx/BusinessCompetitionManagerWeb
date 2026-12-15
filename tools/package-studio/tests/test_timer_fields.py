"""比赛包工坊：财年定时器的解析、生成与校验。"""

import sys
import unittest
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parents[1]
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

import plugin_builder  # noqa: E402
import plugin_source  # noqa: E402
import editors  # noqa: E402


SOURCE = """\
from bcm_plugin_sdk import industry_field

INDUSTRY_KEY = 'timer_studio'
INDUSTRY_NAME = '定时器工坊'
FIELDS = [
    industry_field('labor', '劳动力', timer_enabled=True,
                   timer_trigger='FY_START', timer_op='SET', timer_value=0),
]
"""

SOURCE_REF = """\
from bcm_plugin_sdk import industry_field

INDUSTRY_KEY = 'timer_studio'
INDUSTRY_NAME = '定时器工坊'
FIELDS = [
    industry_field('cash', '现金', table='finance'),
    industry_field('labor', '劳动力', timer_op='SET',
                   timer_value_field='cash'),
]
"""


class TimerStudioTests(unittest.TestCase):
    def test_parse_timer_helper_args(self):
        spec = plugin_source.parse_plugin_source(SOURCE, 'INDUSTRY')
        field = spec['fields'][0]
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerTrigger'], 'FY_START')
        self.assertEqual(field['timerOp'], 'SET')
        self.assertEqual(field['timerValue'], 0)

    def test_generate_timer_pairs(self):
        code = plugin_builder.generate_industry_code({
            'key': 'timer_studio',
            'name': '定时器工坊',
            'fields': [{
                'key': 'labor', 'name': '劳动力', 'type': 'NUMBER',
                'table': 'entity', 'timerEnabled': True,
                'timerTrigger': 'FY_START', 'timerOp': 'SET', 'timerValue': 0,
            }],
        })
        self.assertIn("'timerOp': 'SET'", code)
        self.assertIn("'timerValue': 0", code)
        self.assertIn("'timerEnabled': True", code)

    def test_parse_and_generate_timer_reference_field(self):
        spec = plugin_source.parse_plugin_source(SOURCE_REF, 'INDUSTRY')
        field = spec['fields'][1]
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerValueField'], 'cash')
        self.assertNotIn('timerValue', field)

        code = plugin_builder.generate_industry_code(spec)
        self.assertIn("'timerValueField': 'cash'", code)
        parsed = plugin_source.parse_plugin_source(code, 'INDUSTRY')
        self.assertEqual(parsed['fields'][1]['timerValueField'], 'cash')

    def test_generated_timer_code_round_trips(self):
        code = plugin_builder.generate_industry_code({
            'key': 'timer_studio',
            'name': '定时器工坊',
            'fields': [{
                'key': 'labor', 'name': '劳动力', 'type': 'NUMBER',
                'table': 'entity', 'timerEnabled': True,
                'timerTrigger': 'FY_END', 'timerOp': 'ADD', 'timerValue': 2,
            }],
        })
        spec = plugin_source.parse_plugin_source(code, 'INDUSTRY')
        field = spec['fields'][0]
        self.assertTrue(field['timerEnabled'])
        self.assertEqual(field['timerTrigger'], 'FY_END')
        self.assertEqual(field['timerOp'], 'ADD')
        self.assertEqual(field['timerValue'], 2)

    def test_missing_operation_is_reported(self):
        problem = plugin_builder._timer_problem({
            'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', 'table': 'entity',
            'timerEnabled': True, 'timerTrigger': 'FY_START',
        })
        self.assertIn('操作', problem)

    def test_timer_value_type_is_reported(self):
        problem = plugin_builder._timer_problem({
            'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', 'table': 'entity',
            'timerEnabled': True, 'timerTrigger': 'FY_START',
            'timerOp': 'SET', 'timerValue': '0',
        })
        self.assertIn('数字', problem)

    def test_timer_reference_field_is_validated(self):
        definitions = {'cash': 'NUMBER', 'labor': 'NUMBER'}
        field = {
            'key': 'labor', 'name': '劳动力', 'type': 'NUMBER', 'table': 'entity',
            'timerEnabled': True, 'timerTrigger': 'FY_START',
            'timerOp': 'ADD', 'timerValueField': 'cash',
        }
        self.assertEqual(plugin_builder._timer_problem(field, definitions), '')

        missing = dict(field, timerValueField='no_such_field')
        self.assertIn('未定义', plugin_builder._timer_problem(missing, definitions))

        own = dict(field, timerValueField='labor')
        self.assertIn('自身', plugin_builder._timer_problem(own, definitions))


class RegionTimerValidationTests(unittest.TestCase):
    def test_valid_region_timer(self):
        problems = editors._region_timer_problems([{
            'key': 'market_capacity', 'name': '市场容量', 'type': 'NUMBER',
            'timerEnabled': True, 'timerTrigger': 'FY_START',
            'timerOp': 'ADD', 'timerValue': 5,
        }])
        self.assertEqual(problems, [])

    def test_region_timer_missing_operation(self):
        problems = editors._region_timer_problems([{
            'key': 'market_capacity', 'name': '市场容量', 'type': 'NUMBER',
            'timerEnabled': True, 'timerTrigger': 'FY_START', 'timerValue': 5,
        }])
        self.assertTrue(any('操作' in problem for problem in problems), problems)

    def test_region_text_timer_cannot_add(self):
        problems = editors._region_timer_problems([{
            'key': 'level', 'name': '等级', 'type': 'TEXT',
            'timerEnabled': True, 'timerTrigger': 'FY_END',
            'timerOp': 'ADD', 'timerValue': '一线',
        }])
        self.assertTrue(any('不支持' in problem for problem in problems), problems)

    def test_region_timer_reference_field(self):
        fields = [
            {'key': 'market_capacity', 'name': '市场容量', 'type': 'NUMBER'},
            {'key': 'copied_capacity', 'name': '复制容量', 'type': 'NUMBER',
             'timerEnabled': True, 'timerTrigger': 'FY_START',
             'timerOp': 'SET', 'timerValueField': 'market_capacity'},
        ]
        self.assertEqual(editors._region_timer_problems(fields), [])

        invalid = [dict(fields[0]), dict(fields[1], timerValueField='missing')]
        problems = editors._region_timer_problems(invalid)
        self.assertTrue(any('未定义' in problem for problem in problems), problems)


if __name__ == '__main__':
    unittest.main()
