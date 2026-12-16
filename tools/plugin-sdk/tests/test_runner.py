"""插件 SDK 本地试跑工具（bcm_plugin_sdk.runner）测试。"""

import sys
import tempfile
import unittest
from pathlib import Path

SDK_DIR = Path(__file__).resolve().parents[1]
if str(SDK_DIR) not in sys.path:
    sys.path.insert(0, str(SDK_DIR))

from bcm_plugin_sdk import runner  # noqa: E402

PLUGIN_SOURCE = '''\
CONTRACT_KEY = 'inventory_test'
CONTRACT_NAME = '库存测试合同'
PARTY_ROLES = [
    {'role': 'buyer', 'label': '买方'},
    {'role': 'seller', 'label': '卖方'},
]
INPUT_SCHEMA = [{
    'key': 'materials',
    'label': '材料清单',
    'type': 'LIST:materials',
    'itemLabel': '原料',
}]


def _need(ctx):
    need = {}
    for row in ctx.input_list('materials'):
        name = str(row.get('name') or '').strip()
        if name:
            need[name] = need.get(name, 0.0) + ctx.number(row.get('quantity'))
    return need


def check(ctx):
    stock = ctx.company_field('seller', 'raw_stock', {})
    if not isinstance(stock, dict):
        stock = {}
    problems = []
    for name, qty in _need(ctx).items():
        have = ctx.number(stock.get(name, 0))
        if have < qty:
            problems.append(f'原料「{name}」库存不足')
    return problems


def apply(ctx):
    return [Effect.sub('seller', 'raw_stock', _need(ctx))]
'''


def _case(quantity: int, stock: int) -> dict:
    return {
        'name': f'需要 {quantity}，库存 {stock}',
        'parties': {'buyer': '买方公司', 'seller': '卖方公司'},
        'inputs': {'materials': [{
            'id': 1, 'name': '铁', 'quantity': quantity}]},
        'fields': {'seller': {'raw_stock': {'铁': stock}}},
        'field_types': {'raw_stock': 'DICT'},
    }


class LocalRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.plugin = self.root / 'contract_inventory.py'
        self.plugin.write_text(PLUGIN_SOURCE, encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *cases: dict) -> list[dict]:
        case_path = self.root / 'case.json'
        case_path.write_text(
            __import__('json').dumps({'cases': list(cases)}, ensure_ascii=False),
            encoding='utf-8',
        )
        return runner.run_case_file(self.plugin, case_path)

    def test_check_passes_and_dict_sub_preview(self):
        results = self._run(_case(5, 10))
        result = results[0]
        self.assertEqual(result['errors'], [])
        self.assertTrue(result['check']['passed'])
        self.assertEqual(result['check']['problems'], [])
        self.assertEqual(len(result['effects']), 1)
        change = result['changes'][0]
        self.assertEqual(change['before'], {'铁': 10})
        self.assertEqual(change['after'], {'铁': 5.0})

    def test_check_reports_insufficient_stock(self):
        result = self._run(_case(5, 2))[0]
        self.assertFalse(result['check']['passed'])
        self.assertEqual(len(result['check']['problems']), 1)
        self.assertIn('库存不足', result['check']['problems'][0])
        self.assertEqual(result['changes'][0]['after'], {'铁': -3.0})

    def test_numeric_field_rejects_container_effect(self):
        case = _case(5, 10)
        case['field_types'] = {'raw_stock': 'NUMBER'}
        result = self._run(case)[0]
        self.assertTrue(any('数值字段' in error for error in result['errors']))

    def test_dict_add_sub_requires_dict_value(self):
        source = PLUGIN_SOURCE.replace(
            "Effect.sub('seller', 'raw_stock', _need(ctx))",
            "Effect.sub('seller', 'raw_stock', 5)",
        )
        self.plugin.write_text(source, encoding='utf-8')
        result = self._run(_case(5, 10))[0]
        self.assertEqual(result['changes'], [])
        self.assertTrue(any(
            'DICT 字段' in error and '必须是对象' in error
            for error in result['errors']))

    def test_list_add_sub_requires_list_value(self):
        source = PLUGIN_SOURCE.replace(
            "Effect.sub('seller', 'raw_stock', _need(ctx))",
            "Effect.add('seller', 'tags', {'bad': 1})",
        )
        self.plugin.write_text(source, encoding='utf-8')
        case = _case(5, 10)
        case['fields']['seller']['tags'] = ['a']
        case['field_types']['tags'] = 'LIST'
        result = self._run(case)[0]
        self.assertEqual(result['changes'], [])
        self.assertTrue(any(
            'LIST 字段' in error and '必须是数组' in error
            for error in result['errors']))

    def test_list_add_with_list_value_preview(self):
        source = PLUGIN_SOURCE.replace(
            "Effect.sub('seller', 'raw_stock', _need(ctx))",
            "Effect.add('seller', 'tags', ['c'])",
        )
        self.plugin.write_text(source, encoding='utf-8')
        case = _case(5, 10)
        case['fields']['seller']['tags'] = ['a']
        case['field_types']['tags'] = 'LIST'
        result = self._run(case)[0]
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['changes'][0]['after'], ['a', 'c'])

    def test_add_sub_rejects_scalar_field(self):
        source = PLUGIN_SOURCE.replace(
            "Effect.sub('seller', 'raw_stock', _need(ctx))",
            "Effect.add('seller', 'cash', 5)",
        )
        self.plugin.write_text(source, encoding='utf-8')
        case = _case(5, 10)
        case['fields']['seller']['cash'] = 10
        case['field_types']['cash'] = 'TEXT'
        result = self._run(case)[0]
        self.assertEqual(result['changes'], [])
        self.assertTrue(any(
            'TEXT 字段' in error and '不能使用 ADD' in error
            for error in result['errors']))

    def test_missing_field_type_warns_for_add_sub(self):
        case = _case(5, 10)
        case.pop('field_types')
        result = self._run(case)[0]
        self.assertEqual(result['errors'], [])
        self.assertTrue(any(
            '未声明字段' in warning and '无法校验' in warning
            for warning in result['warnings']))

    def test_unknown_company_reported(self):
        source = PLUGIN_SOURCE.replace(
            "Effect.sub('seller', 'raw_stock', _need(ctx))",
            "Effect.sub('nobody', 'raw_stock', _need(ctx))",
        )
        self.plugin.write_text(source, encoding='utf-8')
        result = self._run(_case(5, 10))[0]
        self.assertTrue(any('未知公司' in error for error in result['errors']))

    def test_party_scoped_fields_and_final_state(self):
        case = {
            'name': '每个参与方给定模拟数据',
            'parties': {
                'buyer': {'company': '买方公司', 'fields': {'cash': 100}},
                'seller': {'company': '卖方公司', 'fields': {'raw_stock': {'铁': 10}}},
            },
            'inputs': {'materials': [{'id': 1, 'name': '铁', 'quantity': 5}]},
            'field_types': {'raw_stock': 'DICT', 'cash': 'NUMBER'},
        }
        result = self._run(case)[0]
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['parties']['buyer'], '买方公司')
        self.assertEqual(result['parties']['seller'], '卖方公司')
        self.assertEqual(result['initialFields']['buyer'], {'cash': 100})
        self.assertEqual(result['initialFields']['seller'], {'raw_stock': {'铁': 10}})
        self.assertEqual(result['finalFields']['buyer'], {'cash': 100})
        self.assertEqual(result['finalFields']['seller'], {'raw_stock': {'铁': 5.0}})

        text = '\n'.join(runner.format_result(result))
        self.assertIn('参与方模拟：', text)
        self.assertIn('buyer = 买方公司', text)
        self.assertIn('seller = 卖方公司', text)
        self.assertIn('字段终值：', text)

    def test_parties_list_format(self):
        case = {
            'name': '参与方数组',
            'parties': [
                {'role': 'buyer', 'company': '买方公司', 'fields': {'cash': 10}},
                {'role': 'seller', 'company': '卖方公司', 'fields': {'raw_stock': {'铁': 10}}},
            ],
            'inputs': {'materials': [{'id': 1, 'name': '铁', 'quantity': 5}]},
        }
        result = self._run(case)[0]
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['parties']['buyer'], '买方公司')
        self.assertEqual(result['finalFields']['seller'], {'raw_stock': {'铁': 5.0}})

    def test_precheck_reports_missing_party_and_input(self):
        case = {
            'name': '缺少数据',
            'parties': {'buyer': {'company': '买方公司', 'fields': {}}},
            'inputs': {},
        }
        result = self._run(case)[0]
        self.assertFalse(result['precheck']['passed'])
        problems = result['precheck']['problems']
        self.assertTrue(any('缺少必选参与方' in item for item in problems))
        self.assertTrue(any('缺少输入项' in item for item in problems))
        text = '\n'.join(runner.format_result(result))
        self.assertIn('提交前校验：未通过', text)

    def test_precheck_notes_unresolved_base_data(self):
        result = self._run(_case(5, 10))[0]
        self.assertTrue(result['precheck']['passed'])
        self.assertTrue(any('REF/LIST' in note for note in result.get('notes') or []))

    def test_optional_party_is_not_auto_filled(self):
        from types import SimpleNamespace
        module = SimpleNamespace(PARTY_ROLES=[
            {'role': 'buyer', 'label': '买方'},
            {'role': 'bank', 'label': '银行', 'optional': True},
        ])
        parties, _, _, _ = runner._parse_party_specs(
            module, {'parties': {'buyer': '买方公司'}})
        self.assertEqual(parties, {'buyer': '买方公司'})
        self.assertNotIn('bank', parties)

    def test_precheck_min_items_and_item_type(self):
        from types import SimpleNamespace
        module = SimpleNamespace(
            PARTY_ROLES=[{'role': 'buyer', 'label': '买方'}],
            INPUT_SCHEMA=[{
                'key': 'materials', 'label': '材料清单', 'type': 'LIST:materials',
                'minItems': 2,
            }],
        )
        problems, notes = runner._precheck_case(module, {
            'parties': {'buyer': '买方公司'},
            'inputs': {'materials': [{
                'id': 1, 'name': '铁', 'quantity': 1}]},
        })
        self.assertTrue(any('至少需要 2 行' in item for item in problems))
        self.assertTrue(any('REF/LIST' in item for item in notes))

    def test_selection_data_filled_from_items(self):
        case = _case(5, 10)
        case['items'] = {'materials': {'铁': {'price': 10}}}
        result = self._run(case)[0]
        self.assertEqual(result['inputs']['materials'][0]['data'], {'price': 10})


if __name__ == '__main__':
    unittest.main()
