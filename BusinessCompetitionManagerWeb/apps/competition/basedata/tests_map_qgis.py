"""QGIS 工程解析：矢量图层与栅格背景层都要识别。"""

import json
from pathlib import Path
from unittest import mock

import shapefile

from django.test import SimpleTestCase, TestCase

from apps.common import context as ctx
from apps.common.testing import temporary_dir
from apps.competition.basedata.map_import_qgis import (
    _city_of, _feature_name, _import_layers, _import_raster_background, _province_of,
    _read_layers,
)
from apps.competition.basedata.models import DataModelRecord, MapNode
from apps.competition.basedata.testing import seed_schema
from apps.global_.competitions.models import Competition
from apps.global_.files.models import MapBackground
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_map_background'
register_competition_db(ALIAS)

_QGS = """<?xml version="1.0"?>
<qgis>
  <projectlayers>
    <maplayer type="vector" id="roads">
      <layername>道路</layername>
      <datasource>./roads.shp</datasource>
      <provider>ogr</provider>
    </maplayer>
    <maplayer type="raster" id="bg">
      <layername>底图</layername>
      <datasource>./background.png</datasource>
      <provider>gdal</provider>
      <extent>
        <xmin>1</xmin><ymin>2</ymin><xmax>11</xmax><ymax>22</ymax>
      </extent>
    </maplayer>
  </projectlayers>
  <layer-tree-group>
    <layer-tree-layer id="roads" checked="Qt::Checked"/>
    <layer-tree-layer id="bg" checked="Qt::Unchecked"/>
  </layer-tree-group>
</qgis>
"""


class ReadLayersTests(SimpleTestCase):
    def test_city_attribute_aliases(self):
        self.assertEqual(_city_of({'CITY': '北安'}), '北安')
        self.assertEqual(_city_of({'归属城市': '南平市'}), '南平市')
        self.assertEqual(_city_of({'name': '铁矿'}), '')

    def test_region_attribute_alias(self):
        self.assertEqual(_province_of({'所属地区': '北安省'}), '北安省')

    def test_feature_name_prefers_name_over_city(self):
        props = {'name': '白沙矿', 'city_name': '白沙', '省份': '白沙省'}
        self.assertEqual(
            _feature_name(props, ['name', 'city_name', '省份'], '矿点', 0),
            '白沙矿')

    def test_mine_feature_name_uses_ore_not_region(self):
        props = {'id': 1, '种类': '铁', '省份': '白沙'}
        self.assertEqual(_feature_name(props, ['id', '种类', '省份'], '矿点', 0), '铁')
        self.assertEqual(
            _feature_name({'Ore_Type': '煤', 'province': '石岭'},
                          ['Ore_Type', 'province'], 'mineral_points', 0),
            '煤')

    def test_non_mine_feature_name_keeps_name_priority(self):
        props = {'city_name': '白沙', '种类': '站点'}
        self.assertEqual(
            _feature_name(props, ['city_name', '种类'], '城市点位', 0), '白沙')

    def test_reads_vector_and_raster(self):
        with temporary_dir('qgis_layers_') as tmp:
            path = Path(tmp) / 'project.qgs'
            path.write_text(_QGS, encoding='utf-8')
            vectors, rasters = _read_layers(path)

        self.assertEqual([item['name'] for item in vectors], ['道路'])
        self.assertEqual([item['name'] for item in rasters], ['底图'])
        self.assertFalse(rasters[0]['visible'])
        self.assertEqual(rasters[0]['provider'], 'gdal')
        self.assertEqual(rasters[0]['bounds'], [1.0, 2.0, 11.0, 22.0])


class RasterBackgroundTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='地图背景测试', code='MAPBG', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)

    def tearDown(self):
        ctx.clear_request_context()

    def test_imports_local_png_as_background(self):
        with temporary_dir('map_bg_') as tmp:
            image = Path(tmp) / 'bg.png'
            image.write_bytes(b'\x89PNG\r\n\x1a\nfake')
            with mock.patch(
                    'apps.competition.basedata.map_import_qgis.default_storage.save',
                    return_value='map_backgrounds/1/qgis.png') as save, \
                 mock.patch(
                    'apps.competition.basedata.map_import_qgis.default_storage.delete'):
                result = _import_raster_background(
                    [{'visible': True, 'source': './bg.png', 'name': '底图',
                      'bounds': [1, 2, 11, 22]}],
                    Path(tmp), Path(tmp))

        self.assertEqual(result['status'], 'IMPORTED')
        self.assertTrue(save.called)
        background = MapBackground.objects.get(competition_id=self.competition.id)
        self.assertEqual(background.file_path, 'map_backgrounds/1/qgis.png')
        self.assertEqual(background.url, '/api/files/view/map_backgrounds/1/qgis.png')
        self.assertEqual(background.bounds, [1, 2, 11, 22])


class MineLayerNamingTests(TestCase):
    """矿点图层：节点名与原料名取矿种，绝不能取省份/地名。"""

    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='矿点命名测试', code='MINENAME', db_name=ALIAS)
        ctx.set_competition_context(self.competition.id, ALIAS)
        seed_schema()

    def tearDown(self):
        ctx.clear_request_context()

    def _write_points(self, path: Path, fields: list[str], rows: list[dict]):
        with shapefile.Writer(str(path), shapeType=shapefile.POINT) as writer:
            for name in fields:
                writer.field(name, 'C' if name != 'id' else 'N')
            for index, row in enumerate(rows, start=1):
                writer.point(index * 10.0, index * 10.0)
                writer.record(*[row.get(name) for name in fields])

    def test_mine_nodes_and_materials_use_ore_column(self):
        with temporary_dir('map_mine_') as tmp:
            cities = Path(tmp) / 'cities.shp'
            self._write_points(
                cities, ['id', 'city_name', 'province'],
                [{'id': 1, 'city_name': '白沙', 'province': '北安省'}])
            mines = Path(tmp) / '矿点.shp'
            self._write_points(
                mines, ['id', '种类', '省份'],
                [{'id': 1, '种类': '铁', '省份': '白沙'},
                 {'id': 2, '种类': '煤', '省份': '白沙'},
                 {'id': 3, '种类': '铁', '省份': '白沙'}])
            report = _import_layers([
                {'name': '城市点位', 'path': str(cities), 'visible': True, 'source': ''},
                {'name': '矿点', 'path': str(mines), 'visible': True, 'source': ''},
            ], replace=True)

        mine_names = sorted(MapNode.objects
                            .filter(node_type__name='矿点')
                            .values_list('name', flat=True))
        self.assertEqual(mine_names, ['煤', '铁', '铁'])
        materials = DataModelRecord.objects.filter(type__key='materials')
        self.assertEqual(sorted(materials.values_list('name', flat=True)),
                         ['煤', '铁'])
        city = MapNode.objects.get(node_type__name='城市点位', name='白沙')
        iron = materials.get(name='铁')
        self.assertEqual(json.loads(iron.data['origin']), ['白沙'])
        # 价格挂在地理节点（城市）上，不能挂到同名的矿点自己身上
        self.assertEqual(json.loads(iron.data['node_prices']), {str(city.id): 0})
        self.assertEqual(report['materials']['pruned'], [])

    def test_import_layers_rolls_back_when_later_step_fails(self):
        """整段导入包在事务里：后续步骤失败时已写入的节点/边全部回滚。"""
        with temporary_dir('map_rollback_') as tmp:
            cities = Path(tmp) / 'cities.shp'
            self._write_points(
                cities, ['id', 'city_name', 'province'],
                [{'id': 1, 'city_name': '白沙', 'province': '北安省'}])
            with mock.patch(
                    'apps.competition.basedata.map_rebuild.rebuild_topology',
                    side_effect=RuntimeError('boom')):
                with self.assertRaises(RuntimeError):
                    _import_layers([
                        {'name': '城市点位', 'path': str(cities),
                         'visible': True, 'source': ''},
                    ], replace=True)
        self.assertFalse(MapNode.objects.exists())
