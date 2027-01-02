"""原料产地：原料名取节点名，所属地区只读矿点导入的 region 属性。"""

import json

from django.test import TestCase

from apps.common import context as ctx
from apps.competition.basedata.map_materials import (
    plan_mine_materials, sync_mine_materials,
)
from apps.competition.basedata.models import DataModelRecord, MapNode, MapNodeType
from apps.competition.basedata.testing import make_record, seed_schema
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_map_materials'
register_competition_db(ALIAS)


class MineMaterialOriginTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='原料归属测试', code='MATCITY', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        seed_schema()
        city_type = MapNodeType.objects.create(name='城市点位', color='#111111')
        mine_type = MapNodeType.objects.create(name='矿点', color='#222222')
        self.city_a = MapNode.objects.create(
            name='北安市', node_type=city_type, x=0, y=0, region='北安省')
        self.city_b = MapNode.objects.create(
            name='南平市', node_type=city_type, x=100, y=100, region='南平省')
        self.iron = MapNode.objects.create(
            name='铁矿', node_type=mine_type, x=1, y=1, region='北安市')
        self.coal = MapNode.objects.create(
            name='煤矿', node_type=mine_type, x=99, y=99, region='南平市')
        # 离北安最近，但没有所属地区字段：必须保持未归属，不能就近兜底
        self.copper = MapNode.objects.create(
            name='铜矿', node_type=mine_type, x=2, y=2, region='')

    def tearDown(self):
        ctx.clear_request_context()

    @staticmethod
    def _materials():
        return DataModelRecord.objects.filter(type__key='materials')

    def test_plan_uses_region_attribute_not_nearest(self):
        plan = plan_mine_materials()['plan']
        self.assertEqual(plan['铁矿']['origins'], {'北安市'})
        self.assertEqual(plan['铁矿']['priceNodes'], {self.city_a.id: '北安市'})
        self.assertEqual(plan['煤矿']['origins'], {'南平市'})
        self.assertEqual(plan['煤矿']['priceNodes'], {self.city_b.id: '南平市'})
        self.assertNotIn('铜矿', plan)
        self.assertIn('铜矿', plan_mine_materials()['unmatched'])

    def test_sync_writes_origin_and_prices_from_region(self):
        sync_mine_materials(apply=True)
        iron = self._materials().get(name='铁矿')
        self.assertEqual(json.loads(iron.data['origin']), ['北安市'])
        self.assertEqual(json.loads(iron.data['node_prices']), {str(self.city_a.id): 0})
        self.assertFalse(self._materials().filter(name='铜矿').exists())

    def test_sync_removes_old_nearest_origin_without_manual_price(self):
        make_record(
            'materials',
            name='铁矿',
            origin=json.dumps(['南平市'], ensure_ascii=False),
            node_prices=json.dumps({str(self.city_b.id): 0}),
            carbon_emission_coefficient=0,
        )
        sync_mine_materials(apply=True)
        iron = self._materials().get(name='铁矿')
        self.assertEqual(json.loads(iron.data['origin']), ['北安市'])
        self.assertEqual(json.loads(iron.data['node_prices']), {str(self.city_a.id): 0})

    def test_site_quotes_follow_map_in_either_import_order(self):
        from . import dataschema as svc
        from .dataschema_data_transfer import import_data_file

        svc.create_type({'name': '城市', 'key': 'sites'})
        svc.create_relation_type({
            'key': 'sites.materials', 'name': '开采费',
            'fromTypeKey': 'sites', 'toTypeKey': 'materials',
            'cardinality': 'many_to_many',
            'attrsSchema': [{'key': 'cost', 'name': '开采费', 'fieldType': 'NUMBER'}],
        })
        make_record('materials', name='铁矿', origin='北安、南平市',
                    carbon_emission_coefficient=0)
        for city in ('北安', '南平市'):
            make_record('sites', name=city)
        payload = {
            'format': 'bcm-data-model-data', 'version': 1, 'types': [],
            'relations': [{'relation': 'sites.materials',
                           'from': {'typeKey': 'sites', 'name': city},
                           'to': {'typeKey': 'materials', 'name': '铁矿'},
                           'attrs': {'cost': cost}}
                          for city, cost in [('北安', 200), ('南平市', 300)]],
        }
        result = import_data_file(payload)
        self.assertEqual(result['pricesFilled'], 1, result)
        iron = self._materials().get(name='铁矿')
        self.assertEqual(json.loads(iron.data['origin']), ['北安市'])
        key = str(self.city_a.id)
        self.assertEqual(json.loads(iron.data['node_prices']), {key: 200})
        self.assertEqual(import_data_file(payload)['pricesFilled'], 0)
        svc.update_record(iron, {'data': {'node_prices': json.dumps({key: 888})}})
        sync_mine_materials(apply=True)
        iron.refresh_from_db()
        self.assertEqual(json.loads(iron.data['node_prices']), {key: 888})
        self.iron.region = '南平市'
        self.iron.save()
        sync_mine_materials(apply=True)
        iron.refresh_from_db()
        self.assertEqual(json.loads(iron.data['node_prices'])[str(self.city_b.id)], 300)

    def test_mine_named_like_city_is_not_a_material(self):
        """矿点名等于城市名 = 旧版把地名当矿种：不能拿来建原料。"""
        MapNode.objects.filter(pk=self.iron.pk).update(name='北安')
        computed = plan_mine_materials()
        self.assertNotIn('北安', computed['plan'])
        self.assertIn('北安', computed['skipped'])

    def test_prune_removes_legacy_place_material(self):
        """旧版按地名生成的原料（产地只有自己、没填价、价格挂在矿点上）导入时清掉。"""
        make_record(
            'materials',
            name='北安',
            origin=json.dumps(['北安'], ensure_ascii=False),
            node_prices=json.dumps({str(self.iron.id): 0}),
            carbon_emission_coefficient=0,
        )
        report = sync_mine_materials(apply=True, prune=True)
        self.assertEqual(report['pruned'], ['北安'])
        self.assertFalse(self._materials().filter(name='北安').exists())

    def test_prune_keeps_manual_prices_and_text_origins(self):
        make_record(
            'materials',
            name='北安',
            origin=json.dumps(['北安'], ensure_ascii=False),
            node_prices=json.dumps({str(self.iron.id): 12}),
            carbon_emission_coefficient=0,
        )
        make_record(
            'materials',
            name='南区', origin='南区',
            node_prices=json.dumps({str(self.iron.id): 0}),
            carbon_emission_coefficient=0,
        )
        report = sync_mine_materials(apply=True, prune=True)
        self.assertEqual(report['pruned'], [])
        self.assertTrue(self._materials().filter(name='北安').exists())
        self.assertTrue(self._materials().filter(name='南区').exists())

    def test_prune_is_opt_in(self):
        make_record(
            'materials',
            name='北安',
            origin=json.dumps(['北安'], ensure_ascii=False),
            node_prices=json.dumps({str(self.iron.id): 0}),
            carbon_emission_coefficient=0,
        )
        report = sync_mine_materials(apply=True)
        self.assertEqual(report['pruned'], [])
        self.assertTrue(self._materials().filter(name='北安').exists())
