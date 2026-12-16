"""物资采购合同（记录型）：清单只填数量，单价由基础数据价折算；落账不动库存资金。"""

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings

from apps.common import context as ctx
from apps.competition.basedata.models import MapNode, MapNodeType
from apps.competition.basedata.testing import make_record, seed_schema
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.global_.competitions.models import Competition
from apps.global_.packages.models import Package, PackagePlugin
from apps.global_.plugins.models import PluginRegistry
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db
from plugins_runtime import loader

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)
PLUGIN_REL = 'plugins/wuzicaigouhetong/1.0.0/contract_wuzicaigouhetong.py'
PLUGIN_KEY = 'wuzicaigouhetong'
TEST_MEDIA_ROOT = Path(__file__).resolve().parent / 'testdata'


@override_settings(MEDIA_ROOT=str(TEST_MEDIA_ROOT))
class SupplyPurchaseContractTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='物资采购赛', code='WZCG', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        seed_schema()

        self.user = get_user_model().objects.create_user(
            username='wzcg_user', password='x' * 12, email='wzcg@test.local',
            is_superuser=True)

        # 记录型合同：只观察库存/资金有没有被动过
        for key, name, field_type in (
            ('yuanliaokucun', '原料库存', IndustryField.FieldType.TEXT),
            ('lingjiankucun', '零件库存', IndustryField.FieldType.TEXT),
            ('chanpinkucun', '产品库存', IndustryField.FieldType.TEXT),
            ('yinhangzhanghu', '银行账户', IndustryField.FieldType.NUMBER),
        ):
            IndustryField.objects.create(
                field_key=key, name=name, field_type=field_type,
                data_table=IndustryField.DataTable.ENTITY)

        node_type = MapNodeType.objects.create(name='城市点位')
        self.city_node = MapNode.objects.create(
            name='松平', region='甲区', node_type=node_type)
        self.records = {('map_nodes', '松平'): self.city_node}

        def add_record(table, name, **data):
            self.records[(table, name)] = make_record(table, name, **data)

        add_record('materials', '铁', origin='甲区', carbon_emission_coefficient=1.0)
        add_record('parts', '齿轮')
        add_record('products', '机床')
        add_record('fuels', '柴油', price_per_liter=6.5)
        add_record('tech_nodes', '自动化产线', research_cost=100)
        add_record(
            'infrastructures', '码头', footprint=10, price=500, activation_price=50)
        add_record('warehouses', '原料仓', capacity=100, price=80, type='MATERIAL')
        add_record(
            'production_lines', '装配线', price=300, labor_count=5, max_per_year=1000)

        self.seller = Company.objects.create(name='卖方公司')
        self.buyer = Company.objects.create(name='买方公司')
        CompanyFieldValue.objects.create(
            company=self.seller, field_key='lingjiankucun', value={'齿轮': 5}, version=1)
        CompanyFieldValue.objects.create(
            company=self.seller, field_key='yinhangzhanghu', value=0, version=1)
        CompanyFieldValue.objects.create(
            company=self.buyer, field_key='lingjiankucun', value={}, version=1)
        CompanyFieldValue.objects.create(
            company=self.buyer, field_key='yinhangzhanghu', value=1000, version=1)

        path = default_storage.path(PLUGIN_REL)
        module, problems = loader.load_plugin(path)
        self.assertEqual(problems, [])
        self.assertEqual(loader.validate_contract_plugin(module), [])
        self.module = module
        registry = PluginRegistry.objects.create(
            kind='CONTRACT', key=PLUGIN_KEY, version='1.0.0',
            sha256=loader.sha256_file(path), name='物资采购合同',
            file_name='contract_wuzicaigouhetong.py', file_path=PLUGIN_REL)
        package = Package.objects.create(
            competition=self.competition, file_name='test.zip',
            status=Package.Status.SUCCESS)
        PackagePlugin.objects.create(
            package=package, plugin=registry, kind='CONTRACT',
            key=PLUGIN_KEY, version='1.0.0')

    def _create(self, inputs, name='物资采购'):
        return engine.create_contract(
            contract_type_key=PLUGIN_KEY,
            plugin_version='1.0.0',
            name=name,
            parties=[
                {'role': '买方', 'companyId': self.buyer.id},
                {'role': '卖方', 'companyId': self.seller.id},
            ],
            inputs=inputs,
            user=self.user,
        )

    def _value(self, company, key):
        ctx.set_competition_context(self.cid, ALIAS)
        row = CompanyFieldValue.objects.filter(company=company, field_key=key).first()
        return row.value if row else None

    def _row(self, table, name, quantity=1):
        record = self.records[(table, name)]
        return {'id': record.id, 'name': record.name, 'quantity': quantity}

    def test_schema_uses_row_id_and_quantity(self):
        """LIST 输入不再有自定义行字段，条目与数量由固定结构承载。"""
        by_key = {item['key']: item for item in self.module.INPUT_SCHEMA}
        self.assertEqual(len(by_key), 9)
        for item in by_key.values():
            self.assertTrue(item['type'].startswith('LIST:'), item)
            self.assertNotIn('fields', item)

    def test_only_parts_list_posts_and_changes_nothing(self):
        contract = self._create({'零件清单': [self._row('parts', '齿轮', 2)]})
        engine.submit_contract(contract, user=self.user)
        engine.confirm_party(contract, user=self.user)
        engine.confirm_party(contract, user=self.user)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.POSTED)

        # 记录型：库存与资金都不动
        self.assertEqual(self._value(self.seller, 'lingjiankucun'), {'齿轮': 5})
        self.assertEqual(self._value(self.buyer, 'lingjiankucun'), {})
        self.assertEqual(self._value(self.buyer, 'yinhangzhanghu'), 1000)
        self.assertEqual(self._value(self.seller, 'yinhangzhanghu'), 0)

    def test_all_nine_lists_accepted(self):
        contract = self._create({
            '原料清单': [self._row('materials', '铁', 3)],
            '零件清单': [self._row('parts', '齿轮', 1)],
            '产品清单': [self._row('products', '机床', 1)],
            '地点清单': [self._row('map_nodes', '松平', 1)],
            '燃料清单': [self._row('fuels', '柴油', 100)],
            '科技树清单': [self._row('tech_nodes', '自动化产线', 1)],
            '基建清单': [self._row('infrastructures', '码头', 1)],
            '仓库清单': [self._row('warehouses', '原料仓', 2)],
            '生产线清单': [self._row('production_lines', '装配线', 1)],
        })
        engine.submit_contract(contract, user=self.user)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.PENDING_PARTY)

    def test_summary_uses_basedata_prices(self):
        contract = self._create({
            '燃料清单': [self._row('fuels', '柴油', 2)],
            '仓库清单': [self._row('warehouses', '原料仓', 2)],
            '基建清单': [self._row('infrastructures', '码头', 1)],
            '生产线清单': [self._row('production_lines', '装配线', 1)],
            '科技树清单': [self._row('tech_nodes', '自动化产线', 1)],
        })
        context = engine.build_context(contract, module=self.module)
        data = self.module.summary(context)
        # 2×6.5 + 2×80 + 1×500 + 1×300 + 1×100
        self.assertEqual(data['lists']['燃料清单']['amount'], 13.0)
        self.assertEqual(data['lists']['仓库清单']['amount'], 160.0)
        self.assertEqual(data['totalAmount'], 13.0 + 160.0 + 500.0 + 300.0 + 100.0)

    def test_every_list_requires_quantity(self):
        with self.assertRaises(engine.ContractError) as caught:
            self._create({
                '地点清单': [{
                    'id': self.city_node.id, 'name': '松平'}],
            })
        self.assertIn('数量', str(caught.exception))

    def test_all_lists_empty_rejected(self):
        contract = self._create({})
        with self.assertRaises(engine.ContractError) as caught:
            engine.submit_contract(contract, user=self.user)
        self.assertIn('至少要填写一项采购清单', str(caught.exception))

    def test_unknown_part_rejected(self):
        with self.assertRaises(engine.ContractError) as caught:
            self._create({'零件清单': [{
                'id': 999999, 'name': '不存在的零件', 'quantity': 1}]})
        self.assertIn('不存在', str(caught.exception))

    def test_unknown_warehouse_rejected(self):
        with self.assertRaises(engine.ContractError) as caught:
            self._create({'仓库清单': [{
                'id': 999999, 'name': '不存在的仓库', 'quantity': 1}]})
        self.assertIn('不存在', str(caught.exception))

    def test_quantity_must_be_positive(self):
        with self.assertRaises(engine.ContractError) as caught:
            self._create({'零件清单': [self._row('parts', '齿轮', 0)]})
        message = str(caught.exception)
        self.assertIn('数量', message)
