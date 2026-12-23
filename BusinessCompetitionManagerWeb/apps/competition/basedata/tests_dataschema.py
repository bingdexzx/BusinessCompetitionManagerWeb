"""数据管理动态建模：类型/字段/记录/关系/发布/默认类型初始化。"""

import json

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.basedata.models import (
    DataModelField, DataModelRecord, DataModelRelation, DataModelRelationType,
    DataModelSchemaVersion, DataModelType,
)
from apps.competition.basedata import dataschema as svc
from apps.competition.basedata import dataschema_storage as storage
from apps.competition.basedata.dataschema_seed import seed_default_schema
from apps.competition.basedata.testing import link, make_record
from apps.common.testing import CompetitionTestCase

ALIAS = 'comp_unittest'

class DataModelingApiTests(CompetitionTestCase):
    competition_name = '动态数据测试赛'
    competition_code = 'DM'

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser(
            username='dm_admin', password='x' * 12, email='dm_admin@test.local')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.base = f'/api/competitions/{self.competition.pk}/data-model'

    def tearDown(self):
        ctx.clear_request_context()

    def _type(self, name='原料', key=None):
        body = {'name': name}
        if key:
            body['key'] = key
        resp = self.client.post(f'{self.base}/types', body, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _field(self, type_id, name='等级', field_type='ENUM', options=None, **extra):
        body = {'name': name, 'fieldType': field_type}
        if options is not None:
            body['options'] = options
        body.update(extra)
        resp = self.client.post(
            f'{self.base}/types/{type_id}/fields', body, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _record(self, type_id, name='示例', data=None):
        resp = self.client.post(
            f'{self.base}/types/{type_id}/records',
            {'name': name, 'data': data or {}}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _import_config(self, config):
        upload = SimpleUploadedFile(
            'data-model-config.json',
            json.dumps(config, ensure_ascii=False).encode('utf-8'),
            content_type='application/json',
        )
        return self.client.post(
            f'{self.base}/config/import', {'file': upload}, format='multipart')

    def test_type_field_publish_and_record_flow(self):
        material = self._type('原料', key='material')
        self.assertEqual(material['key'], 'material')
        grade = self._field(
            material['id'], '等级', 'ENUM', ['基础', '中级', '高级'], required=True)
        self.assertEqual(grade['key'], '等级')
        carbon = self._field(material['id'], '碳排系数', 'NUMBER', unit='tCO2e')
        self.assertEqual(carbon['key'], '碳排系数')
        detail = self.client.get(f'{self.base}/types/{material["id"]}').json()
        self.assertEqual(detail['fieldCount'], 2)
        self.assertEqual(len(detail['fields']), 2)

        resp = self.client.post(f'{self.base}/types/{material["id"]}/publish')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['schemaVersion'], 1)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.assertTrue(DataModelType.objects.get(pk=material['id']).published_at)

        resp = self.client.post(
            f'{self.base}/types/{material["id"]}/records',
            {'name': '铁', 'data': {'碳排系数': 1.2}}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('必填', resp.json()['message'])

        record = self._record(
            material['id'], '铁', {'等级': '基础', '碳排系数': 1.2})
        self.assertEqual(record['code'], 'MATERIAL-0001')
        self.assertEqual(record['data']['等级'], '基础')
        self.assertEqual(record['data']['碳排系数'], 1.2)

        bad = self.client.post(
            f'{self.base}/types/{material["id"]}/records',
            {'name': '铜', 'data': {'等级': '不存在', '碳排系数': 2}}, format='json')
        self.assertEqual(bad.status_code, 400)

        resp = self.client.patch(
            f'{self.base}/records/{record["id"]}',
            {'name': '铁（更新）', 'data': {'碳排系数': 1.5}}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['data']['碳排系数'], 1.5)
        self.assertEqual(resp.json()['data']['等级'], '基础')

        listing = self.client.get(
            f'{self.base}/types/{material["id"]}/records',
            {'filter.等级': '基础'}).json()
        self.assertEqual(listing['total'], 1)

        self.assertEqual(self.client.delete(
            f'{self.base}/records/{record["id"]}').status_code, 200)

    def test_record_codes_auto_generate_per_type(self):
        company = self._type('公司', key='company')
        project = self._type('项目', key='project')
        first = self._record(company['id'], '甲公司')
        second = self._record(company['id'], '乙公司')
        third = self._record(project['id'], '甲项目')
        self.assertEqual(first['code'], 'COMPANY-0001')
        self.assertEqual(second['code'], 'COMPANY-0002')
        self.assertEqual(third['code'], 'PROJECT-0001')

        custom = self.client.post(
            f'{self.base}/types/{company["id"]}/records',
            {'name': '丙公司', 'code': 'CUSTOM-9', 'data': {}}, format='json')
        self.assertEqual(custom.status_code, 201, custom.content)
        self.assertEqual(custom.json()['code'], 'CUSTOM-9')

    def test_unique_field_is_enforced(self):
        dm_type = self._type('公司')
        self._field(dm_type['id'], '编码', 'TEXT', unique=True)
        self._record(dm_type['id'], 'A', {'编码': 'C001'})
        resp = self.client.post(
            f'{self.base}/types/{dm_type["id"]}/records',
            {'name': 'B', 'data': {'编码': 'C001'}}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('已存在', resp.json()['message'])

    def test_field_change_rules(self):
        dm_type = self._type('仓库')
        field = self._field(dm_type['id'], '容量', 'NUMBER', unit='kg')
        self._record(dm_type['id'], '一号仓', {'容量': 100})
        resp = self.client.patch(
            f'{self.base}/fields/{field["id"]}',
            {'fieldType': 'TEXT'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn('已有数据', resp.json()['message'])
        resp = self.client.delete(f'{self.base}/fields/{field["id"]}')
        self.assertEqual(resp.status_code, 409, resp.content)
        resp = self.client.patch(
            f'{self.base}/fields/{field["id"]}', {'unit': '吨'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['unit'], '吨')

    def test_relation_creation_cardinality_and_links(self):
        product = self._type('产品')
        part = self._type('零件')
        resp = self.client.post(
            f'{self.base}/relations',
            {
                'name': '产品零件配比', 'fromTypeKey': product['key'],
                'toTypeKey': part['key'], 'cardinality': 'many_to_many',
                'attrsSchema': [
                    {'key': 'quantity', 'name': '数量', 'fieldType': 'NUMBER',
                     'required': True},
                ],
            }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        relation_type = resp.json()
        p1 = self._record(product['id'], '产品A')
        p2 = self._record(product['id'], '产品B')
        part1 = self._record(part['id'], '零件1')

        url = f'{self.base}/relations/{relation_type["id"]}/links'
        link = self.client.post(url, {
            'fromRecordId': p1['id'], 'toRecordId': part1['id'],
            'attrs': {'quantity': 2},
        }, format='json')
        self.assertEqual(link.status_code, 201, link.content)
        self.assertEqual(link.json()['attrs']['quantity'], 2)
        duplicate = self.client.post(url, {
            'fromRecordId': p1['id'], 'toRecordId': part1['id'],
            'attrs': {'quantity': 2},
        }, format='json')
        self.assertEqual(duplicate.status_code, 409, duplicate.content)
        wrong_type = self.client.post(url, {
            'fromRecordId': p1['id'], 'toRecordId': p2['id'],
            'attrs': {'quantity': 2},
        }, format='json')
        self.assertEqual(wrong_type.status_code, 400)
        missing_attr = self.client.post(url, {
            'fromRecordId': p2['id'], 'toRecordId': part1['id'], 'attrs': {},
        }, format='json')
        self.assertEqual(missing_attr.status_code, 400)

        links = self.client.get(f'{self.base}/records/{p1["id"]}/links').json()
        self.assertEqual(len(links['items']), 1)
        self.assertEqual(links['items'][0]['toRecord']['id'], part1['id'])
        listing = self.client.get(
            f'{self.base}/types/{product["id"]}/records', {'pageSize': 20}).json()
        product_row = next(item for item in listing['items'] if item['id'] == p1['id'])
        self.assertEqual(product_row['links'][0]['relationKey'], relation_type['key'])
        self.assertEqual(product_row['links'][0]['targetId'], part1['id'])
        self.assertEqual(self.client.delete(
            f'{self.base}/links/{link.json()["id"]}').status_code, 200)

    def test_one_to_many_enforces_unique_target(self):
        product = self._type('产成品')
        part = self._type('零件X')
        relation = self.client.post(f'{self.base}/relations', {
            'name': '主零件', 'fromTypeKey': product['key'],
            'toTypeKey': part['key'], 'cardinality': 'one_to_many',
        }, format='json').json()
        a = self._record(product['id'], '产品A')
        b = self._record(product['id'], '产品B')
        c = self._record(part['id'], '零件C')
        url = f'{self.base}/relations/{relation["id"]}/links'
        self.assertEqual(self.client.post(url, {
            'fromRecordId': a['id'], 'toRecordId': c['id']}, format='json'
        ).status_code, 201)
        # 一对多：另一来源不能再关联同一个目标
        resp = self.client.post(url, {
            'fromRecordId': b['id'], 'toRecordId': c['id']}, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)

    def test_default_seed_creates_types_and_is_idempotent(self):
        ctx.set_competition_context(self.competition.pk, ALIAS)
        report = seed_default_schema(publish=True)
        self.assertIn('materials', report['typesCreated'])
        self.assertNotIn('map_nodes', report['typesCreated'])
        self.assertIn('vehicles', report['typesCreated'])
        self.assertEqual(report['fieldsCreated'], 28)
        self.assertTrue(DataModelType.objects.filter(key='materials').exists())
        material_type = DataModelType.objects.get(key='materials')
        self.assertEqual(material_type.table_name, 'materials')
        self.assertTrue({
            'id', 'name', 'code', 'origin', 'carbon_emission_coefficient',
            'node_prices', 'created_at', 'updated_at',
        } <= {column['name'] for column in storage.table_columns_info(material_type)})
        self.assertTrue(DataModelRelationType.objects.filter(
            key='products.parts').exists())
        self.assertTrue(DataModelRelation.objects.count() == 0)
        self.assertTrue(DataModelSchemaVersion.objects.exists())
        # 再次执行不重复创建
        report2 = seed_default_schema(publish=True)
        self.assertEqual(report2['typesCreated'], [])
        self.assertEqual(report2['fieldsCreated'], 0)
        self.assertEqual(report2['relationsCreated'], 0)

    def test_default_type_fill_endpoint_is_removed(self):
        resp = self.client.post(f'{self.base}/bootstrap')
        self.assertEqual(resp.status_code, 404)

    def test_requires_membership_for_read_and_superuser_for_write(self):
        member = get_user_model().objects.create_user(
            username='dm_member', password='x' * 12, email='dm_member@test.local')
        resp = self.client.post(f'{self.base}/types', {'name': '无权限'}, format='json')
        self.assertEqual(resp.status_code, 201)
        self.client.force_authenticate(member)
        self.assertEqual(self.client.get(f'{self.base}/types').status_code, 403)
        resp = self.client.post(f'{self.base}/types', {'name': '无权限'}, format='json')
        self.assertEqual(resp.status_code, 403)

    def test_csv_import_creates_missing_fields_and_names_system_column(self):
        warehouse = self._type('仓库')
        upload = SimpleUploadedFile(
            'warehouses.csv',
            '名称,容量,启用\n一号仓,100,true\n二号仓,200,false\n'.encode('utf-8'),
            content_type='text/csv',
        )
        resp = self.client.post(
            f'{self.base}/types/{warehouse["id"]}/import',
            {'file': upload, 'createFields': 'true'}, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.content)
        report = resp.json()
        self.assertEqual(report['imported'], 2)
        self.assertEqual(report['skipped'], 0)
        created = {item['name']: item for item in report['fieldsCreated']}
        self.assertIn(created['容量']['fieldType'], ('NUMBER', 'INTEGER'))
        self.assertEqual(created['启用']['fieldType'], 'BOOLEAN')
        listing = self.client.get(
            f'{self.base}/types/{warehouse["id"]}/records', {'pageSize': 20}).json()
        self.assertEqual(listing['total'], 2)
        names = {item['name'] for item in listing['items']}
        self.assertEqual(names, {'一号仓', '二号仓'})

    def test_compat_api_reads_dynamic_records_and_relations(self):
        ctx.set_competition_context(self.competition.pk, ALIAS)
        seed_default_schema(publish=False)
        material = make_record(
            'materials', '铁', origin='北安',
            carbon_emission_coefficient=1.5, node_prices='{}')
        part = make_record('parts', '齿轮')
        link('parts.materials', part, material, {'ratio': 2.0})
        resp = self.client.get(
            f'/api/competitions/{self.competition.pk}/basedata/parts',
            {'pageSize': 20})
        self.assertEqual(resp.status_code, 200, resp.content)
        row = resp.json()['items'][0]
        self.assertEqual(row['name'], '齿轮')
        self.assertEqual(row['relations']['materials'][0]['materialId'], material.pk)
        self.assertEqual(row['relations']['materials'][0]['materialName'], '铁')
        self.assertEqual(row['relations']['materials'][0]['ratio'], 2.0)
        # 旧写接口已关闭，避免在固定表已删后产生歧义
        self.assertEqual(self.client.post(
            f'/api/competitions/{self.competition.pk}/basedata/parts',
            {'name': '新零件'}, format='json').status_code, 410)

    def test_physical_table_columns_store_values(self):
        dm_type = self._type('物理测试', 'physical_test')
        self.assertEqual(dm_type['tableName'], 'physical_test')
        field = self._field(dm_type['id'], '容量', 'NUMBER')
        tags_field = self._field(dm_type['id'], '标签', 'LIST')
        self.assertTrue(field['columnName'])
        record = self._record(
            dm_type['id'], '一号', {'容量': 12.5, '标签': ['甲', '乙']})
        ctx.set_competition_context(self.competition.pk, ALIAS)
        with connections[ALIAS].cursor() as cursor:
            cursor.execute(
                f'SELECT {connections[ALIAS].ops.quote_name(field["columnName"])} '
                f'FROM {connections[ALIAS].ops.quote_name("physical_test")} '
                f'WHERE id = %s', [record['id']])
            value = cursor.fetchone()[0]
            self.assertEqual(value, 12.5)
            cursor.execute(
                'SELECT column_name FROM information_schema.columns '
                'WHERE table_name = %s AND table_schema = current_schema()',
                ['dm_records'])
            index_columns = {row[0] for row in cursor.fetchall()}
        self.assertIn('name', index_columns)
        self.assertNotIn('data', index_columns)
        detail = self.client.get(f'{self.base}/records/{record["id"]}').json()
        self.assertEqual(detail['data']['标签'], ['甲', '乙'])
        self.assertTrue(tags_field['columnName'])
        # 更新走物理列
        resp = self.client.patch(
            f'{self.base}/records/{record["id"]}',
            {'data': {'容量': 20}}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        with connections[ALIAS].cursor() as cursor:
            cursor.execute(
                f'SELECT {connections[ALIAS].ops.quote_name(field["columnName"])} '
                f'FROM {connections[ALIAS].ops.quote_name("physical_test")} '
                f'WHERE id = %s', [record['id']])
            self.assertEqual(cursor.fetchone()[0], 20)

        empty_field = self._field(dm_type['id'], '备注', 'TEXT')
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.assertIn(empty_field['columnName'],
                      {c['name'] for c in storage.table_columns_info(
                          DataModelType.objects.get(pk=dm_type['id']))})
        self.assertEqual(self.client.delete(
            f'{self.base}/fields/{empty_field["id"]}').status_code, 200)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.assertNotIn(empty_field['columnName'],
                         {c['name'] for c in storage.table_columns_info(
                             DataModelType.objects.get(pk=dm_type['id']))})

    def test_config_export_contains_schema_without_records(self):
        material = self._type('原料', key='material')
        self._field(
            material['id'], '等级', 'ENUM', ['基础', '中级'],
            required=True, unique=True, unit='级', defaultValue='基础',
            description='等级说明', sortOrder=4)
        self._record(material['id'], '记录不应被导出', {'等级': '基础'})
        product = self._type('产品', key='product')
        part = self._type('零件', key='part')
        relation = self.client.post(f'{self.base}/relations', {
            'key': 'product.part', 'name': '产品零件',
            'fromTypeKey': product['key'], 'toTypeKey': part['key'],
            'cardinality': 'many_to_many',
            'attrsSchema': [
                {'key': 'ratio', 'name': '配比', 'fieldType': 'NUMBER',
                 'required': True},
            ],
        }, format='json')
        self.assertEqual(relation.status_code, 201, relation.content)

        resp = self.client.get(f'{self.base}/config/export')
        self.assertEqual(resp.status_code, 200, resp.content)
        config = resp.json()
        self.assertEqual(config['format'], 'bcm-data-model-config')
        self.assertEqual(config['version'], 1)
        self.assertTrue(config['exportedAt'])
        self.assertEqual(
            [t['key'] for t in config['types']],
            ['material', 'product', 'part'],
        )
        exported_material = config['types'][0]
        self.assertEqual(exported_material['name'], '原料')
        self.assertEqual(exported_material['source'], 'CUSTOM')
        self.assertEqual(exported_material['isActive'], True)
        field = exported_material['fields'][0]
        self.assertEqual(field, {
            'key': '等级',
            'name': '等级',
            'fieldType': 'ENUM',
            'unit': '级',
            'required': True,
            'unique': True,
            'defaultValue': '基础',
            'options': ['基础', '中级'],
            'description': '等级说明',
            'sortOrder': 4,
            'isActive': True,
        })
        for key in ('id', 'tableName', 'columnName', 'recordCount', 'schemaVersion',
                    'publishedAt', 'createdAt', 'updatedAt'):
            self.assertNotIn(key, exported_material)
            self.assertNotIn(key, field)
        exported_relation = config['relations'][0]
        self.assertEqual(exported_relation['key'], 'product.part')
        self.assertEqual(exported_relation['fromTypeKey'], 'product')
        self.assertEqual(exported_relation['toTypeKey'], 'part')
        self.assertEqual(exported_relation['cardinality'], 'many_to_many')
        self.assertEqual(exported_relation['attrsSchema'][0]['key'], 'ratio')
        self.assertNotIn('id', exported_relation)
        self.assertNotIn(
            '记录不应被导出', json.dumps(config, ensure_ascii=False))

    def test_config_import_merges_existing_config_and_preserves_records(self):
        material = self._type('原料', key='material')
        grade = self._field(material['id'], '等级', 'TEXT')
        legacy = self._field(material['id'], '备注', 'TEXT')
        self._record(material['id'], '铁', {
            '等级': '基础', '备注': '保留',
        })
        config = {
            'format': 'bcm-data-model-config',
            'version': 1,
            'types': [
                {
                    'key': 'material', 'name': '原料（导入）',
                    'description': '导入说明', 'icon': '', 'source': 'CUSTOM',
                    'isActive': True,
                    'fields': [
                        {
                            'key': grade['key'], 'name': '等级（导入）',
                            'fieldType': 'TEXT', 'unit': '级',
                            'required': True, 'unique': False,
                            'defaultValue': None, 'options': [],
                            'description': '', 'sortOrder': 5, 'isActive': True,
                        },
                        {
                            'key': 'carbon', 'name': '碳排', 'fieldType': 'NUMBER',
                            'unit': 't', 'required': False, 'unique': False,
                            'defaultValue': 1.2, 'options': [],
                            'description': '', 'sortOrder': 6, 'isActive': True,
                        },
                    ],
                },
                {
                    'key': 'device', 'name': '设备', 'description': '',
                    'icon': '', 'source': 'CUSTOM', 'isActive': True,
                    'fields': [
                        {
                            'key': 'power', 'name': '功率',
                            'fieldType': 'INTEGER', 'unit': 'kW',
                            'required': True, 'unique': False,
                            'defaultValue': None, 'options': [],
                            'description': '', 'sortOrder': 1, 'isActive': True,
                        },
                    ],
                },
            ],
            'relations': [
                {
                    'key': 'material.device', 'name': '原料设备',
                    'fromTypeKey': 'material', 'toTypeKey': 'device',
                    'cardinality': 'one_to_many',
                    'attrsSchema': [
                        {'key': 'share', 'name': '占比', 'fieldType': 'NUMBER',
                         'unit': '%', 'required': False},
                    ],
                    'description': '', 'isActive': True,
                },
            ],
        }

        resp = self._import_config(config)
        self.assertEqual(resp.status_code, 200, resp.content)
        report = resp.json()
        self.assertEqual(report, {
            'ok': True,
            'typesCreated': 1, 'typesUpdated': 1,
            'fieldsCreated': 2, 'fieldsUpdated': 1,
            'relationsCreated': 1, 'relationsUpdated': 0,
        })

        detail = self.client.get(f'{self.base}/types/{material["id"]}').json()
        fields = {item['key']: item for item in detail['fields']}
        self.assertEqual(detail['name'], '原料（导入）')
        self.assertEqual(fields[grade['key']]['name'], '等级（导入）')
        self.assertEqual(fields[grade['key']]['unit'], '级')
        self.assertTrue(fields[grade['key']]['required'])
        self.assertIn(legacy['key'], fields)
        self.assertEqual(fields['carbon']['defaultValue'], 1.2)
        records = self.client.get(
            f'{self.base}/types/{material["id"]}/records').json()
        self.assertEqual(records['total'], 1)
        self.assertEqual(records['items'][0]['name'], '铁')
        self.assertEqual(records['items'][0]['data']['等级'], '基础')
        self.assertEqual(records['items'][0]['data']['备注'], '保留')

        type_keys = {
            item['key'] for item in self.client.get(f'{self.base}/types').json()['items']
        }
        self.assertIn('device', type_keys)
        relations = self.client.get(
            f'{self.base}/relations', {'typeKey': 'device'}).json()['items']
        relation = next(item for item in relations if item['key'] == 'material.device')
        self.assertEqual(relation['fromTypeKey'], 'material')
        self.assertEqual(relation['toTypeKey'], 'device')
        self.assertEqual(relation['cardinality'], 'one_to_many')
        self.assertEqual(relation['attrsSchema'][0]['key'], 'share')

        # 重复导入应保持幂等，不重复创建对象或改动记录
        again = self._import_config(config)
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json(), {
            'ok': True,
            'typesCreated': 0, 'typesUpdated': 2,
            'fieldsCreated': 0, 'fieldsUpdated': 3,
            'relationsCreated': 0, 'relationsUpdated': 1,
        })
        records = self.client.get(
            f'{self.base}/types/{material["id"]}/records').json()
        self.assertEqual(records['total'], 1)

    def test_config_import_rejects_conflicts_without_partial_changes(self):
        material = self._type('原料', key='material')
        capacity = self._field(material['id'], '容量', 'NUMBER')
        self._record(material['id'], '一号', {'容量': 100})
        config = {
            'format': 'bcm-data-model-config',
            'version': 1,
            'types': [
                {
                    'key': 'new_type', 'name': '新类型', 'description': '',
                    'icon': '', 'source': 'CUSTOM', 'isActive': True,
                    'fields': [],
                },
                {
                    'key': 'material', 'name': '原料', 'description': '',
                    'icon': '', 'source': 'CUSTOM', 'isActive': True,
                    'fields': [
                        {
                            'key': capacity['key'], 'name': '容量',
                            'fieldType': 'TEXT', 'unit': '',
                            'required': False, 'unique': False,
                            'defaultValue': None, 'options': [],
                            'description': '', 'sortOrder': 0, 'isActive': True,
                        },
                    ],
                },
            ],
            'relations': [],
        }

        resp = self.client.post(
            f'{self.base}/config/import', config, format='json')
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('已有数据', resp.json()['message'])
        type_keys = {
            item['key'] for item in self.client.get(f'{self.base}/types').json()['items']
        }
        self.assertNotIn('new_type', type_keys)
        detail = self.client.get(f'{self.base}/types/{material["id"]}').json()
        field = next(item for item in detail['fields'] if item['key'] == capacity['key'])
        self.assertEqual(field['fieldType'], 'NUMBER')

    def test_config_import_rejects_relation_structure_conflict(self):
        product = self._type('产品')
        part = self._type('零件')
        resp = self.client.post(f'{self.base}/relations', {
            'name': '产品零件',
            'fromTypeKey': product['key'],
            'toTypeKey': part['key'],
            'cardinality': 'many_to_many',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        relation = resp.json()
        product_record = self._record(product['id'], '产品A')
        part_record = self._record(part['id'], '零件A')
        linked = self.client.post(
            f'{self.base}/relations/{relation["id"]}/links',
            {'fromRecordId': product_record['id'], 'toRecordId': part_record['id']},
            format='json')
        self.assertEqual(linked.status_code, 201, linked.content)

        config = {
            'format': 'bcm-data-model-config',
            'version': 1,
            'types': [],
            'relations': [{
                'key': relation['key'],
                'name': relation['name'],
                'fromTypeKey': product['key'],
                'toTypeKey': part['key'],
                'cardinality': 'one_to_one',
                'attrsSchema': [],
                'description': '',
                'isActive': True,
            }],
        }
        resp = self._import_config(config)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertIn('已有数据', resp.json()['message'])
        current = self.client.get(
            f'{self.base}/relations/{relation["id"]}').json()
        self.assertEqual(current['cardinality'], 'many_to_many')

    def test_config_import_rolls_back_when_a_field_is_invalid(self):
        config = {
            'format': 'bcm-data-model-config',
            'version': 1,
            'types': [
                {
                    'key': 'rollback_type', 'name': '回滚测试',
                    'description': '', 'icon': '', 'source': 'CUSTOM',
                    'isActive': True,
                    'fields': [
                        {
                            'key': 'count', 'name': '数量',
                            'fieldType': 'NUMBER', 'unit': '',
                            'required': False, 'unique': False,
                            'defaultValue': '不是数字', 'options': [],
                            'description': '', 'sortOrder': 0, 'isActive': True,
                        },
                    ],
                },
            ],
            'relations': [],
        }
        resp = self._import_config(config)
        self.assertEqual(resp.status_code, 400, resp.content)
        type_keys = {
            item['key'] for item in self.client.get(f'{self.base}/types').json()['items']
        }
        self.assertNotIn('rollback_type', type_keys)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.assertNotIn(
            'rollback_type', set(connections[ALIAS].introspection.table_names()))

    def test_config_import_validates_file_and_version(self):
        self.assertEqual(
            self._import_config({'format': 'wrong', 'version': 1, 'types': []})
            .status_code, 400)
        self.assertEqual(
            self._import_config({
                'format': 'bcm-data-model-config', 'version': 2, 'types': [],
            }).status_code, 400)
        bad_json = self.client.post(
            f'{self.base}/config/import',
            {'file': SimpleUploadedFile(
                'broken.json', b'{not-json', content_type='application/json')},
            format='multipart')
        self.assertEqual(bad_json.status_code, 400)
        wrong_extension = self.client.post(
            f'{self.base}/config/import',
            {'file': SimpleUploadedFile(
                'config.txt', b'{}', content_type='text/plain')},
            format='multipart')
        self.assertEqual(wrong_extension.status_code, 400)
        missing = self.client.post(
            f'{self.base}/config/import', {}, format='multipart')
        self.assertEqual(missing.status_code, 400)

    def test_config_endpoints_require_superuser(self):
        member = get_user_model().objects.create_user(
            username='dm_config_member', password='x' * 12,
            email='dm_config_member@test.local')
        self.client.force_authenticate(member)
        self.assertEqual(
            self.client.get(f'{self.base}/config/export').status_code, 403)
        upload = SimpleUploadedFile(
            'config.json',
            json.dumps({
                'format': 'bcm-data-model-config', 'version': 1,
                'types': [], 'relations': [],
            }).encode('utf-8'),
            content_type='application/json')
        self.assertEqual(
            self.client.post(
                f'{self.base}/config/import', {'file': upload},
                format='multipart').status_code,
            403)


class DataModelDataTransferTests(CompetitionTestCase):
    """数据文件（记录 + 关系链接）导出/导入。"""

    competition_name = '动态数据文件测试赛'
    competition_code = 'DDF'

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser(
            username='ddf_admin', password='x' * 12, email='ddf_admin@test.local')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.base = f'/api/competitions/{self.competition.pk}/data-model'

    def tearDown(self):
        ctx.clear_request_context()

    def _type(self, name, key=None):
        body = {'name': name}
        if key:
            body['key'] = key
        resp = self.client.post(f'{self.base}/types', body, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _field(self, type_id, name, field_type='TEXT', options=None, **extra):
        body = {'name': name, 'fieldType': field_type}
        if options is not None:
            body['options'] = options
        body.update(extra)
        resp = self.client.post(
            f'{self.base}/types/{type_id}/fields', body, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _record(self, type_id, name, data=None):
        resp = self.client.post(
            f'{self.base}/types/{type_id}/records',
            {'name': name, 'data': data or {}}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _relation(self, key, from_key, to_key, attrs_schema=None):
        resp = self.client.post(f'{self.base}/relations', {
            'key': key, 'name': key, 'fromTypeKey': from_key,
            'toTypeKey': to_key, 'cardinality': 'many_to_many',
            'attrsSchema': attrs_schema or [],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _link(self, relation_type_id, from_record_id, to_record_id, attrs=None):
        resp = self.client.post(
            f'{self.base}/records/{from_record_id}/links',
            {'relationTypeId': relation_type_id, 'fromRecordId': from_record_id,
             'toRecordId': to_record_id, 'attrs': attrs or {}}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def _export(self):
        resp = self.client.get(f'{self.base}/data/export')
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def _import(self, payload):
        upload = SimpleUploadedFile(
            'data-file.json',
            json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            content_type='application/json')
        return self.client.post(
            f'{self.base}/data/import', {'file': upload}, format='multipart')

    def _sample_competition(self):
        material = self._type('原料', key='material')
        self._field(material['id'], '等级', 'ENUM', ['基础', '中级'], required=True)
        part = self._type('零件', key='part')
        relation = self._relation(
            'material.part', material['key'], part['key'],
            [{'key': 'ratio', 'name': '配比', 'fieldType': 'NUMBER',
              'required': True}])
        record_a = self._record(material['id'], '原料A', {'等级': '基础'})
        self._record(material['id'], '原料B', {'等级': '中级'})
        record_p = self._record(part['id'], '零件P')
        self._link(
            relation['id'], record_a['id'], record_p['id'], {'ratio': 2})
        return material, part

    def test_data_export_contains_records_and_links_without_internal_ids(self):
        self._sample_competition()
        data_file = self._export()
        self.assertEqual(data_file['format'], 'bcm-data-model-data')
        self.assertEqual(data_file['version'], 1)
        self.assertTrue(data_file['exportedAt'])
        self.assertEqual(
            [t['key'] for t in data_file['types']], ['material', 'part'])
        material = data_file['types'][0]
        self.assertEqual(len(material['records']), 2)
        record_a = next(
            r for r in material['records'] if r['name'] == '原料A')
        self.assertTrue(record_a['code'])
        self.assertEqual(record_a['data'], {'等级': '基础'})
        part = data_file['types'][1]
        self.assertEqual(
            part['records'],
            [{'code': part['records'][0]['code'], 'name': '零件P', 'data': {}}])
        self.assertEqual(len(data_file['relations']), 1)
        exported_link = data_file['relations'][0]
        self.assertEqual(exported_link['relation'], 'material.part')
        self.assertEqual(
            (exported_link['from']['typeKey'], exported_link['from']['name']),
            ('material', '原料A'))
        self.assertEqual(
            (exported_link['to']['typeKey'], exported_link['to']['name']),
            ('part', '零件P'))
        self.assertEqual(exported_link['attrs'], {'ratio': 2.0})
        self.assertEqual(data_file['skippedNonRecordLinks'], 0)
        dumped = json.dumps(data_file, ensure_ascii=False)
        self.assertNotIn('tableName', dumped)
        self.assertNotIn('column_name', dumped)
        self.assertNotIn('"id"', dumped)

    def test_data_import_recreates_records_and_links_then_is_idempotent(self):
        self._sample_competition()
        data_file = self._export()
        ctx.set_competition_context(self.competition.pk, ALIAS)
        for record in DataModelRecord.objects.all():
            svc.delete_record(record)
        self.assertEqual(DataModelRecord.objects.count(), 0)
        self.assertEqual(DataModelRelation.objects.count(), 0)

        resp = self._import(data_file)
        self.assertEqual(resp.status_code, 200, resp.content)
        report = resp.json()
        self.assertEqual(report['typesMissing'], [])
        self.assertEqual(report['recordsCreated'], 3)
        self.assertEqual(report['recordsSkipped'], 0)
        self.assertEqual(report['linksCreated'], 1)
        self.assertEqual(report['linksSkipped'], 0)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        material = DataModelType.objects.get(key='material')
        record_a = DataModelRecord.objects.get(type=material, name='原料A')
        self.assertEqual(record_a.data, {'等级': '基础'})
        link = DataModelRelation.objects.get()
        self.assertEqual(link.relation_type.key, 'material.part')
        self.assertEqual(link.attrs, {'ratio': 2.0})

        again = self._import(data_file).json()
        self.assertEqual(again['recordsCreated'], 0)
        self.assertEqual(again['recordsSkipped'], 3)
        self.assertEqual(again['linksCreated'], 0)
        self.assertEqual(again['linksSkipped'], 1)

    def test_data_import_reports_missing_types(self):
        payload = {
            'format': 'bcm-data-model-data', 'version': 1,
            'types': [{'key': 'ghost', 'records': [{'name': '幽灵'}]}],
            'relations': [],
        }
        resp = self._import(payload)
        self.assertEqual(resp.status_code, 200, resp.content)
        report = resp.json()
        self.assertEqual(report['typesMissing'], ['ghost'])
        self.assertEqual(report['recordsCreated'], 0)
        self.assertTrue(any('ghost' in item for item in report['errors']))

    def test_data_import_reports_missing_link_records(self):
        material = self._type('原料', key='material')
        part = self._type('零件', key='part')
        self._relation('material.part', material['key'], part['key'])
        self._record(material['id'], '原料A')
        payload = {
            'format': 'bcm-data-model-data', 'version': 1,
            'types': [], 'relations': [
                {'relation': 'material.part',
                 'from': {'typeKey': 'material', 'code': '', 'name': '原料A'},
                 'to': {'typeKey': 'part', 'code': '', 'name': '不存在的零件'},
                 'attrs': {}},
            ],
        }
        report = self._import(payload).json()
        self.assertEqual(report['linksCreated'], 0)
        self.assertEqual(report['linksMissing'], 1)
        self.assertTrue(
            any('端记录不存在' in item for item in report['errors']))
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.assertEqual(DataModelRelation.objects.count(), 0)

    def test_data_import_skips_invalid_rows_and_duplicates(self):
        material = self._type('原料', key='material')
        self._field(material['id'], '等级', 'ENUM', ['基础', '中级'])
        payload = {
            'format': 'bcm-data-model-data', 'version': 1,
            'types': [
                {'key': 'material', 'records': [
                    {'code': '', 'name': '原料A', 'data': {'等级': '基础'}},
                    {'code': '', 'name': '原料A', 'data': {'等级': '中级'}},
                    {'code': '', 'name': '原料坏', 'data': {'等级': '非法'}},
                ]},
            ],
            'relations': [],
        }
        report = self._import(payload).json()
        self.assertEqual(report['recordsCreated'], 1)
        self.assertEqual(report['recordsSkipped'], 1)
        self.assertEqual(len(report['errors']), 1)
        self.assertIn('导入失败', report['errors'][0])
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.assertEqual(
            DataModelRecord.objects.filter(type__key='material').count(), 1)

    def test_data_import_validates_file_and_version(self):
        self.assertEqual(
            self._import({'format': 'wrong', 'version': 1}).status_code, 400)
        self.assertEqual(
            self._import({
                'format': 'bcm-data-model-data', 'version': 2,
            }).status_code, 400)
        broken = SimpleUploadedFile(
            'data.json', b'{not-json', content_type='application/json')
        self.assertEqual(
            self.client.post(
                f'{self.base}/data/import', {'file': broken},
                format='multipart').status_code, 400)
        wrong_extension = SimpleUploadedFile(
            'data.txt', b'{}', content_type='text/plain')
        self.assertEqual(
            self.client.post(
                f'{self.base}/data/import', {'file': wrong_extension},
                format='multipart').status_code, 400)
        self.assertEqual(
            self.client.post(
                f'{self.base}/data/import', {}, format='multipart').status_code,
            400)

    def test_data_endpoints_require_superuser(self):
        member = get_user_model().objects.create_user(
            username='ddf_member', password='x' * 12,
            email='ddf_member@test.local')
        self.client.force_authenticate(member)
        self.assertEqual(
            self.client.get(f'{self.base}/data/export').status_code, 403)
        upload = SimpleUploadedFile(
            'data.json',
            json.dumps({
                'format': 'bcm-data-model-data', 'version': 1,
                'types': [], 'relations': [],
            }).encode('utf-8'),
            content_type='application/json')
        self.assertEqual(
            self.client.post(
                f'{self.base}/data/import', {'file': upload},
                format='multipart').status_code,
            403)
