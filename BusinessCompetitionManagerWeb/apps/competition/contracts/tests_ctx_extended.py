"""合同插件上下文的扩展能力：财年、跨公司字段、区域字段与消费者需求。"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.dryrun import dry_run_contract_plugin
from apps.competition.contracts.models import Contract
from apps.competition.fiscal.models import FiscalYear
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.regions.models import (
    ConsumerDemand,
    Region,
    RegionField,
    RegionFieldValue,
)
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_unittest'
register_competition_db(ALIAS)


class _CtxModule:
    CONTRACT_KEY = 'ctx_extended'
    PARTY_ROLES = [
        {'role': 'buyer', 'label': '买方'},
        {'role': 'seller', 'label': '卖方'},
    ]
    INPUT_SCHEMA = []


class _ExtendedReadModule:
    CONTRACT_KEY = 'ctx_extended'
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        problems = []
        if context.company_region('buyer') != '华东':
            problems.append('买方区域缺失')
        if context.company_field('buyer', 'cash', fiscal_year=0) != 100:
            problems.append('买方历史现金缺失')
        if context.company_field('乙方公司', 'cash', fiscal_year=0) != 200:
            problems.append('跨公司历史现金缺失')
        if context.region_field('华东', 'population') != 120:
            problems.append('区域字段缺失')
        if context.region_demand('华东', '产品A') != 10:
            problems.append('消费者需求缺失')
        if len(context.companies()) != 3:
            problems.append('公司目录不完整')
        if context.fiscal_year() != 1:
            problems.append('财年元信息缺失')
        return problems

    @staticmethod
    def apply(context):
        return []


class ContractContextExtendedTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='ctx扩展赛', code='CTXX', db_name=ALIAS)
        self.cid = self.competition.pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.user = get_user_model().objects.create_user(
            username='ctx_ext_user', password='x' * 12,
            email='ctx_ext@test.local')
        self.fy0 = FiscalYear.objects.create(
            year=0, status=FiscalYear.Status.CLOSED)
        self.fy1 = FiscalYear.objects.create(
            year=1, status=FiscalYear.Status.OPEN)
        self.east = Region.objects.create(name='华东')
        self.south = Region.objects.create(name='华南')
        self.buyer = Company.objects.create(
            name='甲方公司', industry_key='manufacturing', region=self.east)
        self.seller = Company.objects.create(
            name='乙方公司', industry_key='retail', region=self.south)
        self.other = Company.objects.create(
            name='丙方公司', status=Company.Status.WITHDRAWN)

        for key, name, field_type, data_table in (
            ('cash', '现金', IndustryField.FieldType.NUMBER,
             IndustryField.DataTable.FINANCE),
            ('stock', '库存', IndustryField.FieldType.NUMBER,
             IndustryField.DataTable.ENTITY),
            ('location', '所在地', IndustryField.FieldType.TEXT,
             IndustryField.DataTable.ENTITY),
        ):
            IndustryField.objects.create(
                field_key=key, name=name, field_type=field_type,
                data_table=data_table)

        CompanyFieldValue.objects.create(
            company=self.buyer, field_key='cash', fiscal_year=self.fy0,
            value=100, version=1)
        CompanyFieldValue.objects.create(
            company=self.buyer, field_key='cash', fiscal_year=self.fy1,
            value=150, version=1)
        CompanyFieldValue.objects.create(
            company=self.buyer, field_key='stock', value=10, version=1)
        CompanyFieldValue.objects.create(
            company=self.buyer, field_key='location', value='华东', version=1)
        CompanyFieldValue.objects.create(
            company=self.seller, field_key='cash', fiscal_year=self.fy0,
            value=200, version=1)
        CompanyFieldValue.objects.create(
            company=self.seller, field_key='cash', fiscal_year=self.fy1,
            value=250, version=1)
        CompanyFieldValue.objects.create(
            company=self.seller, field_key='stock', value=20, version=1)
        CompanyFieldValue.objects.create(
            company=self.seller, field_key='location', value='华南', version=1)
        CompanyFieldValue.objects.create(
            company=self.other, field_key='stock', value=30, version=1)
        CompanyFieldValue.objects.create(
            company=self.other, field_key='location', value='华东、华南', version=1)

        RegionField.objects.create(
            field_key='population', name='人口',
            field_type='NUMBER', default_value=100)
        RegionField.objects.create(
            field_key='level', name='等级',
            field_type='TEXT', default_value='二线')
        RegionFieldValue.objects.create(
            region=self.east, field_key='population', value=120, version=1)
        RegionFieldValue.objects.create(
            region=self.east, field_key='extra', value=7, version=1)
        RegionFieldValue.objects.create(
            region=self.south, field_key='level', value='一线', version=1)

        ConsumerDemand.objects.create(
            region=self.east, product_name='产品A', quantity=10)
        ConsumerDemand.objects.create(
            region=self.east, product_name='产品B', quantity=5)
        ConsumerDemand.objects.create(
            region=self.south, product_name='产品A', quantity=20)

        self.contract = Contract.objects.create(
            contract_type_key='ctx_extended', name='上下文测试合同',
            status=Contract.Status.DRAFT,
            parties=[
                {'role': 'buyer', 'companyId': self.buyer.id, 'confirmOrder': 0},
                {'role': 'seller', 'companyId': self.seller.id, 'confirmOrder': 1},
            ],
            inputs={}, unified_number='CTXX-FY1-00001', round_no=1,
            fiscal_year=self.fy1, is_backfill=False,
            created_by=self.user.id)
        self.context = engine.build_context(self.contract, module=_CtxModule)

    def test_contract_metadata(self):
        self.assertEqual(self.context.fiscal_year(), 1)
        self.assertFalse(self.context.is_backfill())
        self.assertEqual(self.context.parties(), {
            'buyer': '甲方公司', 'seller': '乙方公司'})
        info = self.context.contract()
        self.assertEqual(info['id'], self.contract.id)
        self.assertEqual(info['name'], '上下文测试合同')
        self.assertEqual(info['contract_type'], 'ctx_extended')
        self.assertEqual(info['round'], 1)
        self.assertEqual(info['status'], Contract.Status.DRAFT)
        self.assertFalse(info['is_backfill'])
        self.assertEqual(info['fiscal_year'], 1)

    def test_company_field_current_and_history(self):
        self.assertEqual(self.context.company_field('buyer', 'cash'), 150)
        self.assertEqual(self.context.company_field('buyer', 'stock'), 10)
        # 财务字段支持指定财年，且不会读到未来财年
        self.assertEqual(self.context.company_field(
            'buyer', 'cash', fiscal_year=0), 100)
        self.assertEqual(self.context.company_field(
            'buyer', 'cash', fiscal_year=2), 150)
        self.assertEqual(self.context.company_field(
            'buyer', 'cash', fiscal_year=-1, default=7), 7)
        # 实体字段没有财年维度，指定财年时回落无财年值
        self.assertEqual(self.context.company_field(
            'buyer', 'stock', fiscal_year=0), 10)
        self.assertEqual(self.context.company_field_history('buyer', 'cash'), [
            {'fiscalYear': 0, 'value': 100},
            {'fiscalYear': 1, 'value': 150},
        ])
        self.assertEqual(self.context.company_field_history('buyer', 'stock'), [
            {'fiscalYear': None, 'value': 10},
        ])
        self.assertEqual(self.context.company_field_history('buyer', 'missing'), [])
        self.assertEqual(self.context.company_field(
            'missing-company', 'cash', default='x'), 'x')

    def test_company_ref_by_name_and_id_across_companies(self):
        self.assertEqual(self.context.company_field('乙方公司', 'cash'), 250)
        self.assertEqual(self.context.company_field(
            self.other.id, 'stock'), 30)
        self.assertEqual(self.context.company_field('丙方公司', 'cash', default=9), 9)
        self.assertEqual(self.context.company_field(
            '丙方公司', 'stock', fiscal_year=0), 30)
        self.assertEqual(self.context.company_industry('不存在公司'), None)
        self.assertEqual(self.context.company_industry('乙方公司'), 'retail')

        fields = self.context.company_fields('buyer', fiscal_year=0)
        self.assertEqual(fields['cash'], 100)
        self.assertEqual(fields['stock'], 10)
        self.assertEqual(fields['location'], '华东')
        self.assertEqual(self.context.company_fields('buyer')['cash'], 150)
        other_fields = self.context.company_fields('丙方公司')
        self.assertEqual(other_fields['cash'], 0)
        self.assertEqual(other_fields['stock'], 30)
        self.assertEqual(other_fields['location'], '华东、华南')
        self.assertEqual(
            self.context.company_field_history('丙方公司', 'location'),
            [{'fiscalYear': None, 'value': '华东、华南'}],
        )

    def test_company_regions_and_directory(self):
        self.assertEqual(self.context.company_region('buyer'), '华东')
        self.assertEqual(self.context.company_region('seller'), '华南')
        self.assertEqual(self.context.company_regions('buyer'), ['华东'])
        self.assertEqual(
            self.context.company_regions('丙方公司'), ['华东', '华南'])
        self.assertEqual(self.context.company_region('丙方公司'), '华东')
        self.assertEqual(
            self.context.company_region('missing', '默认'), '默认')

        companies = self.context.companies()
        by_name = {item['name']: item for item in companies}
        self.assertEqual(set(by_name), {'甲方公司', '乙方公司', '丙方公司'})
        self.assertEqual(by_name['丙方公司']['regions'], ['华东', '华南'])
        self.assertEqual(by_name['丙方公司']['status'], Company.Status.WITHDRAWN)
        self.assertNotIn('fields', by_name['甲方公司'])
        self.assertEqual(
            self.context.company('buyer')['name'], '甲方公司')
        self.assertIsNone(self.context.company('missing'))

    def test_region_fields_and_demand(self):
        self.assertEqual(self.context.regions(), ['华东', '华南'])
        self.assertEqual(self.context.region_field('华东', 'population'), 120)
        self.assertEqual(
            self.context.region_field(self.east.id, 'level'), '二线')
        self.assertEqual(self.context.region_field('华南', 'level'), '一线')
        self.assertEqual(self.context.region_field('华东', 'missing'), None)
        self.assertEqual(
            self.context.region_field('华南', 'missing', 'fallback'), 'fallback')
        self.assertEqual(self.context.region_fields('华东'), {
            'population': 120, 'level': '二线', 'extra': 7})
        self.assertEqual(self.context.region_fields('不存在'), {})
        self.assertEqual(self.context.region_demand('华东'), 15)
        self.assertEqual(self.context.region_demand(self.east.id, '产品A'), 10)
        self.assertEqual(self.context.region_demand('华南', '产品B'), 0)
        self.assertEqual(self.context.region_demand('不存在'), 0)

    def test_unknown_company_and_region_returns_empty(self):
        self.assertEqual(self.context.company_field('unknown', 'cash'), 0)
        self.assertEqual(self.context.company_fields('unknown'), {})
        self.assertEqual(self.context.company_regions('unknown'), [])
        self.assertEqual(self.context.region_fields('unknown'), {})
        self.assertEqual(self.context.region_demand('unknown'), 0)

    def test_dry_run_injects_extended_context(self):
        with mock.patch(
                'apps.competition.contracts.dryrun.contract_module_for',
                return_value=_ExtendedReadModule):
            result = dry_run_contract_plugin(
                contract_type_key='ctx_extended',
                company_ids=[self.buyer.id],
            )
        self.assertEqual(result['problems'], [])
        self.assertEqual(result['error'], '')
