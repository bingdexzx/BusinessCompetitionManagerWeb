"""区域归属统一口径测试（拷问决策⑥）：总览、需求重算、consumerDemand 公式统一为
Company.region FK ∪ location 匹配（含多值 location）。

此前三套口径并存：总览只按 location==节点名精确匹配（忽略 FK、不支持多值）、
需求重算与 consumerDemand 公式只看 FK、合同写资格是并集。统一后三处一致。
"""

from django.test import TestCase
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.competition.basedata.models import MapNode, MapNodeType
from apps.competition.companies.models import Company
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.regions.models import ConsumerDemand, Region
from apps.competition.regions import services as region_services
from apps.competition.regions.views import _map_overview
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db
from django.contrib.auth import get_user_model

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class RegionScopeUnionTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='区域口径赛', code='RSC', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.user = get_user_model().objects.create_user(
            username='rsc_user', password='x' * 12, email='rsc@test.local',
            is_superuser=True)
        CompetitionMembership.objects.create(
            user=self.user, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN)

        node_type = MapNodeType.objects.create(name='城市')
        MapNode.objects.create(name='松平', region='华东', node_type=node_type)
        MapNode.objects.create(name='漓江', region='华南', node_type=node_type)
        self.region_east = Region.objects.create(name='华东')
        self.region_south = Region.objects.create(name='华南')

        self.location_field = IndustryField.objects.create(
            field_key='location', name='所在地', field_type='TEXT', plugin_key='maker')
        self.demand_field = IndustryField.objects.create(
            field_key='demand_view', name='需求观测', field_type='NUMBER',
            plugin_key='maker', is_calculated=True, formula='consumerDemand * 2')

        ConsumerDemand.objects.create(
            region=self.region_east, product_name='P1', quantity=10)
        ConsumerDemand.objects.create(
            region=self.region_south, product_name='P1', quantity=7)

        # FK 指派：location 不匹配任何节点
        self.fk_company = Company.objects.create(
            name='指派公司', industry_key='maker', region=self.region_east)
        CompanyFieldValue.objects.create(
            company=self.fk_company, field_key='location',
            fiscal_year=None, value=' nonexistent ', version=1)
        # 多值 location：同时命中两个区域的节点名
        self.loc_company = Company.objects.create(name='多区域公司', industry_key='maker')
        CompanyFieldValue.objects.create(
            company=self.loc_company, field_key='location',
            fiscal_year=None, value='松平,漓江', version=1)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _overview(self):
        ctx.set_competition_context(self.cid, ALIAS)
        resp = self.client.get(f'/api/competitions/{self.cid}/regions/map-overview')
        self.assertEqual(resp.status_code, 200, resp.content)
        return {row['region']: row for row in resp.json()}

    def _company_ids(self, region_name):
        rows = self._overview()
        return {c['id'] for c in rows[region_name]['companies']}

    # ------------------------------------------------------------ 总览口径

    def test_overview_includes_fk_assigned_company(self):
        self.assertIn(self.fk_company.id, self._company_ids('华东'))

    def test_overview_multi_value_location_matches_both_regions(self):
        ids_east = self._company_ids('华东')
        ids_south = self._company_ids('华南')
        self.assertIn(self.loc_company.id, ids_east)
        self.assertIn(self.loc_company.id, ids_south)

    # ------------------------------------------------------------ 服务层口径

    def test_region_company_ids_union(self):
        ctx.set_competition_context(self.cid, ALIAS)
        east = region_services.region_company_ids(self.region_east)
        south = region_services.region_company_ids(self.region_south)
        self.assertEqual(east, {self.fk_company.id, self.loc_company.id})
        self.assertEqual(south, {self.loc_company.id})

    def test_company_region_ids_fk_first_plus_location(self):
        ctx.set_competition_context(self.cid, ALIAS)
        # FK 公司的 location 不匹配任何节点 → 仅 FK 区域
        self.assertEqual(
            region_services.company_region_ids(self.fk_company),
            [self.region_east.id])
        # 多值 location 公司：无 FK，两个区域都命中
        self.assertEqual(
            region_services.company_region_ids(self.loc_company),
            [self.region_east.id, self.region_south.id])

    # ------------------------------------------------------------ 需求重算口径

    def test_consumer_demand_special_key_covers_union(self):
        ctx.set_competition_context(self.cid, ALIAS)
        # 多区域公司 = 两个区域需求之和；FK 公司 = 其 FK 区域需求
        self.assertEqual(
            region_services.consumer_demand_total_for_regions(
                region_services.company_region_ids(self.loc_company)), 17.0)
        self.assertEqual(
            region_services.consumer_demand_total_for_regions(
                region_services.company_region_ids(self.fk_company)), 10.0)

    def test_demand_recompute_reaches_fk_and_location_companies(self):
        from apps.competition.industries.models import CompanyFieldValue as CFV

        ctx.set_competition_context(self.cid, ALIAS)
        region_services.recompute_region_demands(self.region_east.id)
        values = {
            (row.company_id, row.value) for row in CFV.objects.filter(field_key='demand_view')
        }
        self.assertIn((self.fk_company.id, 20.0), values)   # 华东需求 10 × 2
        # 多区域公司：consumerDemand = 华东+华南 = 17 → 34（统一口径后的正确值）
        self.assertIn((self.loc_company.id, 34.0), values)
