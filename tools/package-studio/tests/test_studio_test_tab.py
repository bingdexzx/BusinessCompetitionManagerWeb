"""比赛包工坊「测试」页签的纯逻辑与整包运行测试。"""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parents[1]
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

import core  # noqa: E402
import test_ui  # noqa: E402

PLUGIN_SOURCE = '''\
CONTRACT_KEY = 'inventory_studio_test'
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
    'fields': [{'key': 'quantity', 'label': '数量', 'type': 'NUMBER'}],
}]


def check(ctx):
    stock = ctx.company_field('seller', 'raw_stock', {})
    need = {}
    for row in ctx.input_list('materials'):
        name = str(row.get('item') or '').strip()
        if name:
            need[name] = need.get(name, 0.0) + ctx.number(row.get('quantity'))
    problems = []
    for name, qty in need.items():
        if ctx.number((stock or {}).get(name, 0)) < qty:
            problems.append(f'库存不足：{name}')
    return problems


def apply(ctx):
    need = {}
    for row in ctx.input_list('materials'):
        name = str(row.get('item') or '').strip()
        if name:
            need[name] = need.get(name, 0.0) + ctx.number(row.get('quantity'))
    return [Effect.sub('seller', 'raw_stock', need)]
'''


class StudioTestHelpers(unittest.TestCase):
    def test_parties_and_typed_values(self):
        case = {
            'parties': {
                'buyer': {'company': '买方公司', 'fields': {'cash': 1000}},
                'seller': {'company': '卖方公司', 'fields': {'raw_stock': {'铁': 10}}},
            },
            'fields': {'buyer': {'cash': 2000}},
        }
        parties = test_ui._normalize_case_parties(case)
        self.assertEqual(parties['buyer']['fields']['cash'], 2000)
        self.assertEqual(parties['seller']['fields']['raw_stock'], {'铁': 10})
        self.assertEqual(test_ui._parse_typed_value('DICT', '{"铁": 10}'), {'铁': 10})
        self.assertEqual(test_ui._parse_typed_value('LIST', '[1, 2]'), [1, 2])
        self.assertEqual(test_ui._parse_typed_value('NUMBER', '3'), 3)
        self.assertTrue(test_ui._parse_typed_value('BOOL', 'true'))
        self.assertEqual(
            test_ui._case_field_type(
                {'seller': {'raw_stock': 'DICT'}}, 'seller', '卖方公司', 'raw_stock', {}),
            'DICT')
        self.assertEqual(
            test_ui._case_field_type({'raw_stock': 'DICT'}, 'seller', '', 'raw_stock', 0),
            'DICT')

    def test_package_path_rejects_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'pkg'
            root.mkdir()
            with self.assertRaises(core.StudioError):
                core.package_path(root, '../outside.py')
            with self.assertRaises(core.StudioError):
                core.package_path(root, '/absolute.py')
            self.assertEqual(
                core.package_path(root, 'plugins/contract_x.py'),
                (root / 'plugins' / 'contract_x.py').resolve())

    def test_repair_permissions_requires_package_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(core.StudioError):
                core.repair_permissions(tmp)


class StudioPackageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'pkg'
        (self.root / 'plugins').mkdir(parents=True)
        plugin = self.root / 'plugins' / 'contract_inventory_studio.py'
        plugin.write_text(PLUGIN_SOURCE, encoding='utf-8')
        sha = hashlib.sha256(plugin.read_bytes()).hexdigest()
        (self.root / 'manifest.yaml').write_text(
            'packageVersion: "1.0"\n'
            'plugins:\n'
            '  - file: plugins/contract_inventory_studio.py\n'
            '    kind: CONTRACT\n'
            '    key: inventory_studio_test\n'
            '    name: 库存测试合同\n'
            '    version: 1.0.0\n'
            f'    sha256: {sha}\n',
            encoding='utf-8',
        )
        self.case = {
            'name': '库存充足',
            'contract': 'inventory_studio_test',
            'parties': {
                'buyer': {'company': '买方公司', 'fields': {'cash': 1000}},
                'seller': {'company': '卖方公司', 'fields': {'raw_stock': {'铁': 10}}},
            },
            'inputs': {'materials': [{'item': '铁', 'quantity': 5}]},
            'field_types': {'raw_stock': 'DICT', 'cash': 'NUMBER'},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_write_and_run_case(self):
        core.write_test_cases(self.root, [self.case])
        cases = core.read_test_cases(self.root)
        self.assertEqual(cases[0]['contract'], 'inventory_studio_test')
        self.assertEqual(cases[0]['parties']['seller']['fields'], {'raw_stock': {'铁': 10}})
        ok, output = core.test_contract_case(
            self.root, 'inventory_studio_test', cases[0])
        self.assertTrue(ok)
        self.assertIn('check：通过', output)
        self.assertIn('"铁": 5.0', output)

    def test_run_whole_package_and_ignore_tests_in_zip(self):
        core.write_test_cases(self.root, [self.case])
        ok, output = core.test_package(self.root)
        self.assertTrue(ok)
        self.assertIn('整包试跑汇总', output)
        self.assertIn('check 未通过：0 个', output)

        # tests/ 不应被打进比赛包
        self.assertTrue((self.root / 'tests' / 'cases.json').is_file())
        import package_tools
        out_zip = Path(self.tmp.name) / 'out.zip'
        code = package_tools.cmd_build(
            __import__('argparse').Namespace(directory=str(self.root), out=str(out_zip)))
        self.assertEqual(code, 0)
        import zipfile
        with zipfile.ZipFile(out_zip) as archive:
            names = archive.namelist()
        self.assertFalse(any(name.startswith('tests/') for name in names))
        self.assertIn('manifest.yaml', names)

    def test_precheck_failure_blocks_package_test(self):
        bad = dict(self.case)
        bad['inputs'] = {}
        core.write_test_cases(self.root, [bad])
        ok, output = core.test_package(self.root)
        self.assertFalse(ok)
        self.assertIn('提交前校验未通过', output)
        self.assertIn('提交前校验未通过用例', output)

        ok_single, single_output = core.test_contract_case(
            self.root, 'inventory_studio_test', bad)
        self.assertFalse(ok_single)
        self.assertIn('提交前校验：未通过', single_output)

    def test_save_sheet_refreshes_manifest_sha256(self):
        headers = ['contractTypeKey', 'name', 'partiesJSON', 'inputsJSON']
        rows = [['inventory_studio_test', '合同一', '[]', '{}']]
        target = self.root / 'sheets' / 'contracts.xlsx'
        core.save_sheet(self.root, 'sheets/contracts.xlsx', 'contracts', headers, rows)
        manifest = core.summary(self.root)['manifest']
        entry = next(item for item in manifest['sheets']
                     if item['file'] == 'sheets/contracts.xlsx')
        self.assertEqual(entry['sha256'], hashlib.sha256(target.read_bytes()).hexdigest())

        rows[0][1] = '合同二'
        core.save_sheet(self.root, 'sheets/contracts.xlsx', 'contracts', headers, rows)
        manifest = core.summary(self.root)['manifest']
        entry = next(item for item in manifest['sheets']
                     if item['file'] == 'sheets/contracts.xlsx')
        self.assertEqual(entry['sha256'], hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == '__main__':
    unittest.main()
