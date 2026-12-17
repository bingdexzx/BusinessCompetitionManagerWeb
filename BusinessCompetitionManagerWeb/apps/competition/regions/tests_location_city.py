"""选址写城市点位名的区域归属：location 记号命中地图节点名时按节点所属省份归属。

选址合同把公司 location 设为城市点位名（如「松平」）；总览/需求已按节点名归区，
合同的 region 上下文（company_region(s)）与区域效果资格（company_belongs_to_region）
也必须同口径解析为省份。
"""

from django.test import TestCase

from apps.common import context as ctx
from apps.competition.basedata.models import MapNode, MapNodeType
from apps.competition.companies.models import Company
from apps.competition.industries.models import CompanyFieldValue
from apps.competition.regions import services as region_services
from apps.competition.regions.models import Region
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_loc_city'
register_competition_db(ALIAS)


class LocationCityTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='选址城市归属赛', code='LCT', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        node_type = MapNodeType.objects.create(name='城市点位')
        MapNode.objects.create(name='松平', region='长平省', node_type=node_type)
        MapNode.objects.create(name='漓江', region='平湖省', node_type=node_type)
        self.changping = Region.objects.create(name='长平省')
        self.pinghu = Region.objects.create(name='平湖省')

    def _company(self, location):
        company = Company.objects.create(name=f'公司-{location}')
        CompanyFieldValue.objects.create(
            company=company, field_key='location', fiscal_year=None,
            value=location, version=1)
        return company

    def test_city_name_resolves_to_province(self):
        company = self._company('松平')
        self.assertEqual(region_services.company_region_names(company), ['长平省'])
        self.assertTrue(region_services.company_belongs_to_region(company, self.changping))
        self.assertFalse(region_services.company_belongs_to_region(company, self.pinghu))

    def test_multi_city_tokens_resolve_to_both_provinces(self):
        company = self._company('松平、漓江')
        self.assertEqual(
            set(region_services.company_region_names(company)), {'长平省', '平湖省'})
        self.assertTrue(region_services.company_belongs_to_region(company, self.changping))
        self.assertTrue(region_services.company_belongs_to_region(company, self.pinghu))

    def test_province_name_and_unknown_token_kept(self):
        self.assertEqual(
            region_services.company_region_names(self._company('平湖省')), ['平湖省'])
        self.assertEqual(
            region_services.company_region_names(self._company('不存在的地方')), ['不存在的地方'])
        self.assertTrue(region_services.company_belongs_to_region(
            self._company('平湖省'), self.pinghu))
