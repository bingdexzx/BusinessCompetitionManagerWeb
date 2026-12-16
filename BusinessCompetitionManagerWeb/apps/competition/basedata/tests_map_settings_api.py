"""地图配置接口：map-settings 只下发图层元信息，面几何按图层懒加载。"""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connections
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.basedata.models import MapSettings
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_map_payload'
register_competition_db(ALIAS)

# 模拟 QGIS 导入的面几何（省份平面图这类图层要素多、体积大）
PLANE_FEATURES = [
    {'name': f'省{i}', 'rings': [[[float(i), 0.0], [float(i) + 1, 0.0],
                                  [float(i) + 1, 1.0], [float(i), 1.0]]]}
    for i in range(3)
]


class MapSettingsPayloadTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='地图配置接口', code='MCFG', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        self.admin = get_user_model().objects.create_superuser(
            username='map_cfg_admin', password='x' * 12, email='map_cfg@test.local')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.base = f'/api/competitions/{self.competition.id}'
        settings = MapSettings.load()
        settings.mode = MapSettings.MODE_GEO
        settings.bounds = [0.0, 0.0, 10.0, 10.0]
        settings.regions = [{'name': '区域', 'rings': [[[0, 0], [1, 0], [1, 1]]]}]
        settings.layers = [
            {'name': '省份平面图', 'kind': 'POLYGON', 'role': 'DECORATION',
             'color': '#123456', 'visible': True, 'features': PLANE_FEATURES},
            {'name': '城市点位', 'kind': 'POINT', 'role': 'NODE', 'color': '#654321',
             'visible': True, 'nodeTypeId': 3, 'features': []},
        ]
        settings.save()

    def tearDown(self):
        ctx.clear_request_context()

    def test_map_settings_returns_layer_meta_only(self):
        response = self.client.get(f'{self.base}/basedata/map-settings')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['mode'], MapSettings.MODE_GEO)
        self.assertEqual(body['bounds'], [0.0, 0.0, 10.0, 10.0])
        layers = {layer['name']: layer for layer in body['layers']}
        self.assertEqual(layers['省份平面图']['featureCount'], len(PLANE_FEATURES))
        self.assertEqual(layers['省份平面图']['role'], 'DECORATION')
        # 元信息里 features 恒为空数组（兼容旧版前端），几何走 map-layer 接口
        self.assertEqual(layers['省份平面图']['features'], [])
        self.assertNotIn('regions', body)     # 面几何不再随元信息下发
        self.assertLess(len(response.content), 2048)

    def test_map_layer_returns_geometry(self):
        response = self.client.get(
            f'{self.base}/basedata/map-layer', {'name': '省份平面图'})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['name'], '省份平面图')
        self.assertEqual(body['features'], PLANE_FEATURES)

    def test_map_layer_requires_name(self):
        response = self.client.get(f'{self.base}/basedata/map-layer')
        self.assertEqual(response.status_code, 400)

    def test_map_layer_unknown_returns_404(self):
        response = self.client.get(
            f'{self.base}/basedata/map-layer', {'name': '不存在的图层'})
        self.assertEqual(response.status_code, 404)

    def test_map_settings_reads_lightweight_meta_not_layers_geometry(self):
        """map-settings 只读 layers_meta/region_names 轻量列，不加载几 MB 的 layers 几何。"""
        cache.clear()
        with CaptureQueriesContext(connections[ALIAS]) as queries:
            response = self.client.get(f'{self.base}/basedata/map-settings')
        self.assertEqual(response.status_code, 200)
        sql = '\n'.join(query['sql'] for query in queries.captured_queries)
        self.assertIn('"map_settings"."layers_meta"', sql)
        self.assertNotIn('"map_settings"."layers"', sql)
        self.assertNotIn('"map_settings"."regions"', sql)

    def test_save_syncs_lightweight_meta_columns(self):
        """保存 MapSettings 时自动派生 layers_meta / region_names（含存量迁移口径）。"""
        ctx.set_competition_context(self.competition.id, ALIAS)
        settings = MapSettings.objects.get(pk=1)
        layers = {layer['name']: layer for layer in settings.layers_meta}
        self.assertEqual(layers['省份平面图']['featureCount'], len(PLANE_FEATURES))
        self.assertEqual(layers['省份平面图']['role'], 'DECORATION')
        self.assertEqual(layers['城市点位']['nodeTypeId'], 3)
        self.assertNotIn('features', layers['省份平面图'])
        self.assertEqual(settings.region_names, ['区域'])

    def test_map_layer_geometry_still_works_from_layers(self):
        """面几何懒加载仍从 layers 原始列取（不受摘要化影响）。"""
        response = self.client.get(
            f'{self.base}/basedata/map-layer', {'name': '省份平面图'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['features'], PLANE_FEATURES)
