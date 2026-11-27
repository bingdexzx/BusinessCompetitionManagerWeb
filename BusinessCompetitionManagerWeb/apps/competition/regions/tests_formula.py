"""区域字段公式（2026-11）：写值后按公式重算同区域其它字段。"""

from django.test import TestCase

from apps.common import context as ctx
from apps.competition.regions.models import Region, RegionField
from apps.competition.regions.services import read_region_value, write_region_value
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest_formula'
register_competition_db(ALIAS)


class RegionFormulaTests(TestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.competition = Competition.objects.create(
            name='区域公式赛', code='RFX', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.region = Region.objects.create(name='华东')

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def _field(self, key, name, formula='', default=0, field_type='NUMBER'):
        return RegionField.objects.create(
            field_key=key, name=name, field_type=field_type,
            default_value=default, formula=formula)

    def test_formula_recomputed_on_write(self):
        self._field('renkou', '人口', default=0)
        self._field('zongchanzhi', '总产值', formula='renkou * 2')
        write_region_value(self.region.id, 'renkou', 10)
        self.assertEqual(read_region_value(self.region.id, 'zongchanzhi'), 20)

    def test_formula_chain_in_dependency_order(self):
        self._field('a', 'A', default=0)
        self._field('b', 'B', formula='a + 1')
        self._field('c', 'C', formula='b * 10')
        write_region_value(self.region.id, 'a', 4)
        self.assertEqual(read_region_value(self.region.id, 'b'), 5)
        self.assertEqual(read_region_value(self.region.id, 'c'), 50)

    def test_formula_uses_default_when_value_missing(self):
        self._field('pop', '人口', default=7)
        self._field('double', '两倍', formula='pop * 2')
        write_region_value(self.region.id, 'other', 1)  # 触发一次重算
        self.assertEqual(read_region_value(self.region.id, 'double'), 14)

    def test_cycle_does_not_hang_or_crash(self):
        self._field('x', 'X', formula='y + 1')
        self._field('y', 'Y', formula='x + 1')
        write_region_value(self.region.id, 'x', 1)
        self.assertEqual(read_region_value(self.region.id, 'x'), 1)

    def test_non_number_field_with_formula_ignored(self):
        self._field('name', '名称', field_type='TEXT')
        self._field('alias', '别名', field_type='TEXT', formula='name + 1')
        write_region_value(self.region.id, 'name', 'abc')
        self.assertIsNone(read_region_value(self.region.id, 'alias'))

    def test_formula_uses_consumer_demand_builtin(self):
        from apps.competition.regions.models import ConsumerDemand

        ConsumerDemand.objects.create(region=self.region, product_name='P1', quantity=30)
        ConsumerDemand.objects.create(region=self.region, product_name='P2', quantity=12)
        self._field('demand_total', '需求总量', formula='consumerDemand')
        self._field('demand_x2', '需求两倍', formula='consumerDemand * 2')
        write_region_value(self.region.id, 'other', 1)
        self.assertEqual(read_region_value(self.region.id, 'demand_total'), 42)
        self.assertEqual(read_region_value(self.region.id, 'demand_x2'), 84)

    def test_consumer_demand_change_recomputes_region_formula(self):
        from apps.competition.regions.models import ConsumerDemand
        from apps.competition.regions.services import recompute_region_demands

        self._field('demand_total', '需求总量', formula='consumerDemand')
        ConsumerDemand.objects.create(region=self.region, product_name='P1', quantity=5)
        recompute_region_demands(self.region.id)
        self.assertEqual(read_region_value(self.region.id, 'demand_total'), 5)
        ConsumerDemand.objects.create(region=self.region, product_name='P2', quantity=7)
        recompute_region_demands(self.region.id)
        self.assertEqual(read_region_value(self.region.id, 'demand_total'), 12)