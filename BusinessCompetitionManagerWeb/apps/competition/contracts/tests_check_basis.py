"""检查依据只记录插件本次 check 实际读取的字段。"""

from apps.common.testing import CompetitionTestCase
from apps.competition.companies.models import Company
from apps.competition.contracts import context as contract_context
from apps.competition.contracts.models import Contract
from apps.competition.industries.models import CompanyFieldValue, IndustryField


class _FieldReadingModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        cash = context.company_field('buyer', 'cash', 0)
        fields = context.company_fields('buyer')
        problems = []
        if cash < 100:
            problems.append('买方资金不足')
        if 'stock' not in fields:
            problems.append('缺少库存字段')
        return problems

    @staticmethod
    def apply(context):
        return []


class _IterateAllFieldsModule:
    PARTY_ROLES = [{'role': 'buyer', 'label': '买方'}]
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        # 插件主动遍历全部字段，全部字段都属于本次检查依据。
        listed = list(context.company_fields('buyer').items())
        return [] if listed else ['公司没有字段']

    @staticmethod
    def apply(context):
        return []


class ContractCheckBasisTests(CompetitionTestCase):
    competition_name = '检查依据测试赛'
    competition_code = 'CHKB'

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='依据公司')
        for key, name, field_type in (
            ('cash', '现金', IndustryField.FieldType.NUMBER),
            ('stock', '库存', IndustryField.FieldType.NUMBER),
            ('location', '所在地', IndustryField.FieldType.TEXT),
        ):
            IndustryField.objects.create(
                field_key=key, name=name, field_type=field_type,
                data_table=IndustryField.DataTable.ENTITY)
        for key, value in (('cash', 150), ('stock', 10), ('location', '华东')):
            CompanyFieldValue.objects.create(
                company=self.company, field_key=key, value=value, version=1)
        self.contract = Contract.objects.create(
            contract_type_key='basis_test', name='检查依据合同',
            status=Contract.Status.DRAFT,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, round_no=0, created_by=1)

    def test_basis_keeps_only_fields_read_by_check(self):
        problems, basis = contract_context.run_check_ex(
            _FieldReadingModule, self.contract)
        self.assertEqual(problems, [])
        self.assertEqual(basis, {'buyer': {'cash': 150, 'stock': 10}})

    def test_basis_includes_all_fields_when_plugin_reads_all(self):
        _, basis = contract_context.run_check_ex(
            _IterateAllFieldsModule, self.contract)
        self.assertEqual(basis, {
            'buyer': {'cash': 150, 'stock': 10, 'location': '华东'},
        })
