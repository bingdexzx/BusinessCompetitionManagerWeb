"""LIST 类型输入（原料清单）：校验、存储、插件读取、试跑样例。"""

from unittest import mock

from django.test import SimpleTestCase, TestCase

from apps.common import context as ctx
from apps.competition.basedata import dataschema as basedata_schema
from apps.competition.basedata.models import MapNode, MapNodeType
from apps.competition.basedata.testing import link, make_record, seed_schema
from apps.competition.companies.models import Company
from apps.competition.contracts import engine, inputs
from apps.competition.contracts.dryrun import dry_run_contract_plugin
from apps.competition.regions.models import Region
from plugins_runtime.api import ContractContext
from apps.common.testing import CompetitionTestCase

ALIAS = 'comp_unittest'

class _FakeModule:
    PARTY_ROLES = [{'role': 'buyer'}]
    INPUT_SCHEMA = [
        {
            'key': 'materials',
            'label': '原料清单',
            'type': 'LIST:materials',
            'itemLabel': '原料',
            'minItems': 1,
        },
    ]

    @staticmethod
    def check(context):
        return []

    @staticmethod
    def apply(context):
        return []

class InputResolutionTests(SimpleTestCase):
    def test_numeric_strings_and_missing_references(self):
        module = type('Plugin', (), {'INPUT_SCHEMA': [
            {'key': 'amount', 'type': 'NUMBER'}, {'key': 'item', 'type': 'REF:items'},
            {'key': 'items', 'type': 'LIST:items'}]})
        self.assertEqual(engine.enrich_context_inputs(module, {'amount': '100'})['amount'], 100)
        row = {'id': 1, 'quantity': 2, 'data': {'price': 50}}
        with mock.patch.object(inputs, '_selection_item', return_value=None):
            for payload in ({'item': row}, {'items': [row]}):
                with self.assertRaisesMessage(engine.ContractError, '失效'):
                    engine.enrich_context_inputs(module, payload)


class MaterialListValidationTests(SimpleTestCase):
    def setUp(self):
        self.module = _FakeModule
        self.parties = [{'role': 'buyer', 'companyId': 1}]
        patcher = mock.patch.object(
            inputs, '_selection_item',
            return_value={'id': 1, 'name': '铁', 'data': {}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_list_rejected(self):
        problems = engine._validate_inputs(self.module, self.parties, {})
        self.assertTrue(any('缺少输入项 原料清单' in p for p in problems), problems)

    def test_empty_list_rejected(self):
        problems = engine._validate_inputs(self.module, self.parties, {'materials': []})
        self.assertTrue(any('缺少输入项 原料清单' in p for p in problems), problems)

    def test_row_without_item_rejected(self):
        problems = engine._validate_inputs(
            self.module, self.parties, {'materials': [{'quantity': 3}]})
        self.assertTrue(any('缺少原料' in p for p in problems), problems)

    def test_row_quantity_must_be_number(self):
        problems = engine._validate_inputs(
            self.module, self.parties,
            {'materials': [{'id': 1, 'name': '铁', 'quantity': 'abc'}]})
        self.assertTrue(any('数量' in p for p in problems), problems)

    def test_row_quantity_must_be_positive(self):
        problems = engine._validate_inputs(
            self.module, self.parties,
            {'materials': [{'id': 1, 'name': '铁', 'quantity': 0}]})
        self.assertTrue(any('数量必须大于 0' in p for p in problems), problems)

class NewInputTypesTests(CompetitionTestCase):
    """REF 下拉校验、载具/城市/公司清单、配套 item_detail。"""
    competition_name = '输入项赛'
    competition_code = 'INTYPES'

    def setUp(self):
        super().setUp()
        seed_schema()

        self.buyer = Company.objects.create(name='买方公司', industry_key='industry1')
        self.seller = Company.objects.create(name='卖方公司', industry_key='industry1')

        fuel = make_record('fuels', '柴油', price_per_liter=6.5)
        self.truck = make_record(
            'vehicles', '卡车', fuel_consumption_per_km=0.2,
            max_material_cargo=10, max_part_cargo=5, max_product_cargo=2,
            price=120, carbon_emission=1.5)
        self.truck2 = make_record(
            'vehicles', '拖车', fuel_consumption_per_km=0.1,
            max_material_cargo=5, max_part_cargo=2, max_product_cargo=1,
            price=80, carbon_emission=1.0)
        link('vehicles.fuel', self.truck, fuel)
        city_type = MapNodeType.objects.create(name='城市点位')
        mine_type = MapNodeType.objects.create(name='矿点')
        self.city = MapNode.objects.create(name='松平', region='甲区', node_type=city_type)
        self.mine = MapNode.objects.create(name='铁矿1', region='甲区', node_type=mine_type)
        self.region = Region.objects.create(name='甲区')

        self.module = _FakeModule  # 只有空 schema，下面按需替换
        self.parties = [{'role': 'buyer', 'companyId': self.buyer.id}]

    def _validate(self, schema, inputs):
        module = type('M', (), {
            'PARTY_ROLES': [{'role': 'buyer', 'label': '买方'}],
            'INPUT_SCHEMA': schema,
            'check': staticmethod(lambda c: []),
            'apply': staticmethod(lambda c: []),
        })
        return engine._validate_inputs(module, self.parties, inputs)

    def test_ref_company_must_exist(self):
        schema = [{'key': 'company', 'label': '公司', 'type': 'REF:companies'}]
        self.assertEqual(
            self._validate(schema, {'company': {
                'id': self.seller.id, 'name': '卖方公司'}}), [])
        problems = self._validate(schema, {'company': {
            'id': 999999, 'name': '不存在公司'}})
        self.assertTrue(any('不存在' in p for p in problems), problems)

    def test_ref_city_only_accepts_city_nodes(self):
        schema = [{'key': 'city', 'label': '地点', 'type': 'REF:cities'}]
        self.assertEqual(
            self._validate(schema, {'city': {'id': self.city.id, 'name': '松平'}}), [])
        problems = self._validate(schema, {'city': {
            'id': self.mine.id, 'name': '铁矿1'}})
        self.assertTrue(any('不存在' in p for p in problems), problems)

    def test_ref_region_requires_region_record(self):
        schema = [{'key': 'region', 'label': '区域', 'type': 'REF:regions'}]
        self.assertEqual(
            self._validate(schema, {'region': {'id': self.region.id, 'name': '甲区'}}), [])
        problems = self._validate(schema, {'region': {
            'id': 999999, 'name': '不存在区'}})
        self.assertTrue(any('不存在' in p for p in problems), problems)

    def test_vehicle_list_requires_existing_vehicle(self):
        schema = [{
            'key': 'vehicles', 'label': '载具清单', 'type': 'LIST:vehicles',
            'itemLabel': '载具',
        }]
        self.assertEqual(
            self._validate(schema, {'vehicles': [{
                'id': self.truck.id, 'name': '卡车', 'quantity': 2}]}), [])
        problems = self._validate(schema, {'vehicles': [{
            'id': 999999, 'name': '飞机', 'quantity': 1}]})
        self.assertTrue(any('不存在' in p for p in problems), problems)

    def test_company_and_city_lists(self):
        schema = [
            {'key': 'companies', 'label': '公司清单', 'type': 'LIST:companies',
             'itemLabel': '公司'},
            {'key': 'cities', 'label': '城市清单', 'type': 'LIST:cities',
             'itemLabel': '城市'},
        ]
        self.assertEqual(
            self._validate(schema, {
                'companies': [{
                    'id': self.seller.id, 'name': '卖方公司', 'quantity': 1}],
                'cities': [{'id': self.city.id, 'name': '松平', 'quantity': 2}],
            }),
            [],
        )
        problems = self._validate(schema, {
            'companies': [{'id': 999999, 'name': '不存在公司', 'quantity': 1}],
            'cities': [{'id': self.mine.id, 'name': '铁矿1', 'quantity': 1}],
        })
        self.assertEqual(len(problems), 2, problems)

    def test_item_details_for_new_tables(self):
        ctx.set_competition_context(self.cid, ALIAS)
        vehicles = engine.basedata_item_details('vehicles')
        self.assertEqual(vehicles['卡车']['price'], 120.0)
        self.assertNotIn('fuel', vehicles['卡车'])

        cities = engine.basedata_item_details('cities')
        self.assertIn('松平', cities)
        self.assertNotIn('铁矿1', cities)
        self.assertEqual(cities['松平']['region'], '甲区')

        companies = engine.basedata_item_details('companies')
        self.assertEqual(companies['买方公司']['industry'], 'industry1')

    def test_ctx_links_returns_raw_related_record(self):
        context = ContractContext(links_provider=engine.basedata_links)
        ctx.set_competition_context(self.cid, ALIAS)
        rows = context.links('vehicles', '卡车', 'vehicles.fuel')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['type'], 'fuels')
        self.assertEqual(rows[0]['name'], '柴油')
        self.assertEqual(rows[0]['data']['price_per_liter'], 6.5)
        self.assertEqual(context.related(
            'vehicles', '卡车', 'vehicles.fuel')[0]['name'], '柴油')

    def test_custom_dynamic_type_can_be_used_by_list_and_ref_inputs(self):
        basedata_schema.create_type({'key': 'custom_ore', 'name': '自定义矿'})
        blue = make_record('custom_ore', '蓝矿')
        red = make_record('custom_ore', '红矿')
        schema = [
            {'key': 'ores', 'label': '自定义清单', 'type': 'LIST:custom_ore',
             'itemLabel': '矿'},
            {'key': 'ore', 'label': '自定义引用', 'type': 'REF:custom_ore'},
        ]
        self.assertEqual(
            self._validate(schema, {
                'ores': [{'id': blue.id, 'name': '蓝矿', 'quantity': 3}],
                'ore': {'id': blue.id, 'name': '蓝矿'}}), [])
        problems = self._validate(schema, {
            'ores': [{'id': red.id, 'name': '红矿', 'quantity': 1}],
            'ore': {'id': 999999, 'name': '红矿'}})
        self.assertTrue(any('不存在' in p for p in problems), problems)

    def test_context_inputs_include_data_and_keep_order(self):
        module = type('M', (), {'INPUT_SCHEMA': [
            {'key': 'company', 'label': '公司', 'type': 'REF:companies'},
            {'key': 'vehicles', 'label': '载具清单', 'type': 'LIST:vehicles'},
        ]})
        enriched = engine.enrich_context_inputs(module, {
            'company': {'id': self.seller.id, 'name': '旧名称'},
            'vehicles': [
                {'id': self.truck.id, 'name': '卡车', 'quantity': 2},
                {'id': self.truck2.id, 'name': '拖车', 'quantity': 1},
            ],
        })
        self.assertEqual(enriched['company']['name'], '卖方公司')
        self.assertEqual(enriched['company']['data']['industry'], 'industry1')
        self.assertEqual([row['id'] for row in enriched['vehicles']],
                         [self.truck.id, self.truck2.id])
        self.assertEqual(enriched['vehicles'][0]['quantity'], 2.0)
        self.assertEqual(enriched['vehicles'][0]['data']['price'], 120.0)

class MaterialListStorageTests(CompetitionTestCase):
    competition_name = '原料清单赛'
    competition_code = 'MLIST'

    def setUp(self):
        super().setUp()
        seed_schema()
        self.company = Company.objects.create(name='买方公司')
        self.iron = make_record(
            'materials', '铁', origin='甲', carbon_emission_coefficient=1.0)

    def test_valid_list_passes_and_unknown_material_rejected(self):
        with mock.patch.object(engine, 'load_contract_module_simple', return_value=_FakeModule):
            contract = engine.create_contract(
                contract_type_key='city_deal', plugin_version='1.0.0', name='原料合同',
                parties=[{'role': 'buyer', 'companyId': self.company.id}],
                inputs={'materials': [{
                    'id': self.iron.id, 'name': '铁', 'quantity': 10}]},
                user=mock.Mock(id=1, username='tester'))
            self.assertEqual(contract.inputs['materials'][0]['id'], self.iron.id)
            self.assertEqual(contract.inputs['materials'][0]['name'], '铁')

            with self.assertRaises(engine.ContractError) as caught:
                engine.create_contract(
                    contract_type_key='city_deal', plugin_version='1.0.0', name='坏原料',
                    parties=[{'role': 'buyer', 'companyId': self.company.id}],
                    inputs={'materials': [{
                        'id': 999999, 'name': '不存在', 'quantity': 1}]},
                    user=mock.Mock(id=1, username='tester'))
        self.assertIn('不存在', str(caught.exception))

    def test_plugin_reads_list_via_ctx(self):
        context = ContractContext(inputs=engine.enrich_context_inputs(_FakeModule, {
            'materials': [
                {'id': self.iron.id, 'name': '铁', 'quantity': 10},
            ],
        }))
        rows = context.input_list('materials')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], self.iron.id)
        self.assertEqual(rows[0]['name'], '铁')
        self.assertEqual(rows[0]['data']['origin'], '甲')
        self.assertEqual(context.number(rows[0]['quantity']), 10.0)
        self.assertEqual(context.input_list('不存在'), [])

    def test_dry_run_synthesizes_one_row(self):
        with mock.patch('apps.competition.contracts.dryrun.contract_module_for',
                        return_value=_FakeModule):
            result = dry_run_contract_plugin(contract_type_key='city_deal')
        rows = result['inputs']['materials']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], self.iron.id)
        self.assertEqual(rows[0]['name'], '铁')
        self.assertEqual(rows[0]['quantity'], 1)
