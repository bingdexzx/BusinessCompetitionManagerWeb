"""初始字段载入后公式字段立即重算。

- initialize_company_values（公司分配时的初始字段载入）自身触发公式重算；
- 首个财年开启迁移无财年财务初始值（_seed_first_year_finance_values）后，
  对该财年的公式字段重算（不再等后续合同落账/手工改值才触发）。
"""

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fiscal import services as fiscal_services
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.industries.services import initialize_company_values
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

ALIAS = 'comp_init_rec'
register_competition_db(ALIAS)


class InitialFieldFormulaRecomputeTests(TestCase):
    databases = {'default', ALIAS}

    @classmethod
    def tearDownClass(cls):
        ctx.clear_request_context()
        super().tearDownClass()

    def setUp(self):
        self.competition = Competition.objects.create(
            name='初始字段重算赛', code='IFR', db_name=ALIAS)
        ctx.set_competition_context(self.competition.pk, ALIAS)
        self.user = get_user_model().objects.create_user(
            username='ifr_root', password='x' * 12, email='ifr@test.local',
            is_superuser=True)
        IndustryField.objects.create(
            field_key='paidInCapital', name='实收资本', field_type='NUMBER',
            data_table=IndustryField.DataTable.FINANCE)
        IndustryField.objects.create(
            field_key='equity', name='所有者权益', field_type='NUMBER',
            data_table=IndustryField.DataTable.FINANCE,
            is_calculated=True, formula='paidInCapital * 2')
        IndustryField.objects.create(
            field_key='note', name='备注', field_type='TEXT',
            data_table=IndustryField.DataTable.ENTITY)
        self.company = Company.objects.create(name='甲公司', industry_key='raw')

    def _value(self, key, fiscal_year=None):
        return CompanyFieldValue.objects.filter(
            company=self.company, field_key=key, fiscal_year=fiscal_year).first()

    def test_initialize_recomputes_formula_fields_immediately(self):
        created = initialize_company_values(
            self.company, {'paidInCapital': 500, 'note': 'hi', 'equity': 999})
        # 公式字段 equity 不写初始值（跳过），只建 paidInCapital 与 note 两行
        self.assertEqual(created, 2)
        row = self._value('equity')
        self.assertIsNotNone(row)
        self.assertEqual(row.value, 1000)  # 500 * 2，立即重算

    def test_first_year_open_recomputes_after_initial_migration(self):
        # 开财年前直接写入无财年财务初始值（未触发重算的状态）
        CompanyFieldValue.objects.create(
            company=self.company, field_key='paidInCapital', value=800, version=1)
        fy = fiscal_services.open_fiscal_year(user=self.user)
        row = self._value('equity', fiscal_year=fy)
        self.assertIsNotNone(row)
        self.assertEqual(row.value, 1600)
