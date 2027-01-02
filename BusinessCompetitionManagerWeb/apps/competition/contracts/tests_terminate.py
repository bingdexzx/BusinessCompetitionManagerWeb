"""合同终止：回滚当前轮次恢复字段值 → 置已终止 → 解冻 → 原因留痕。"""

from unittest import mock

from django.contrib.auth import get_user_model

from apps.competition.companies.models import Company
from apps.competition.contracts import engine
from apps.competition.contracts.models import Contract, ContractFieldEffect
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.ledger.models import ContractFreeze
from apps.global_.memberships.models import CompetitionMembership
from plugins_runtime.api import Effect
from apps.common.testing import CompetitionTestCase

User = get_user_model()

class _FakeModule:
    PARTY_ROLES = [{'role': 'buyer'}]
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        return []

    @staticmethod
    def apply(context):
        return [Effect(company='buyer', field='cash', op='ADD', value=50)]

class TerminateContractTests(CompetitionTestCase):
    competition_name = '终止测试赛'
    competition_code = 'TERM'

    def setUp(self):
        super().setUp()
        self.company = Company.objects.create(name='终止公司')
        self.user = User.objects.create_user(
            username='term_user', password='x' * 12, email='term@test.local', is_superuser=True)
        CompetitionMembership.objects.create(
            user=self.user, competition=self.competition,
            identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[self.company.id])
        IndustryField.objects.create(
            field_key='cash', name='现金', field_type=IndustryField.FieldType.NUMBER,
            data_table=IndustryField.DataTable.ENTITY)
        CompanyFieldValue.objects.create(
            company=self.company, field_key='cash', fiscal_year=None, value=100, version=1)

    def _posted_contract(self):
        contract = Contract.objects.create(
            contract_type_key='purchase', name='终止合同',
            status=Contract.Status.PENDING_EXEC,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='TERM-FY0-00001', round_no=0,
            created_by=self.user.id)
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule):
            engine.execute_and_post(contract, operator=self.user)
        return contract

    def test_reduced_spending_is_checked_after_reversing_original(self):
        class Spend(_FakeModule):
            INPUT_SCHEMA = [{'key': 'amount', 'type': 'NUMBER'}]

            @staticmethod
            def check(context):
                if context.company_field('buyer', 'cash', 0) < context.input('amount'):
                    return ['余额不足']
                return []

            @staticmethod
            def apply(context):
                return [Effect('buyer', 'cash', 'SUB', context.input('amount'))]

        c = Contract.objects.create(
            contract_type_key='purchase', parties=[dict(role='buyer', companyId=self.company.pk)],
            status='PENDING_EXEC', created_by=self.user.id, inputs={'amount': 80},
            unified_number='TERM-FY0-00003')
        with mock.patch.object(engine, 'load_contract_module', return_value=Spend):
            engine.execute_and_post(c, operator=self.user)
            self.assertEqual(CompanyFieldValue.objects.get(company=self.company).value, 20)
            engine.request_modify(c, user=self.user, reason='降低支出')
            engine.review_modify(c, user=self.user, approve=True)
            engine.submit_changes(c, user=self.user, inputs={'amount': 70})
            self.assertEqual(CompanyFieldValue.objects.get(company=self.company).value, 20)
            engine.review_modify(c, user=self.user, approve=True)
            engine.confirm_party(c, user=self.user)
            self.assertEqual(CompanyFieldValue.objects.get(company=self.company).value, 30)

    def test_two_reversals_in_either_order(self):
        from apps.competition.management.commands.audit_contract_balances import inspect_balances

        for reverse in (True, False):
            first = self._posted_contract()
            first.unified_number = f'TERM-{reverse}-A'
            first.save()
            second = self._posted_contract()
            second.unified_number = f'TERM-{reverse}-B'
            second.save()
            for contract in ([first, second] if reverse else [second, first]):
                engine.terminate_contract(contract, user=self.user, reason='撤销')
            self.assertEqual(CompanyFieldValue.objects.get(company=self.company).value, 100)
            self.assertEqual(list(inspect_balances()), [])
        CompanyFieldValue.objects.filter(company=self.company).update(value=99)
        self.assertEqual(next(inspect_balances())['expected'], 100)

    def test_root_termination_during_modification_requires_preview(self):
        contract = self._posted_contract()
        engine.request_modify(contract, user=self.user, reason='调整')
        with self.assertRaisesRegex(engine.ContractError, '预览'):
            engine.terminate_contract(contract, user=self.user, reason='结束')
        preview = engine.termination_preview(contract, self.user)
        with self.assertRaises(engine.ContractConflict):
            engine.terminate_contract(contract, user=self.user, reason='结束', impact_version='old')
        engine.terminate_contract(contract, user=self.user, reason='结束',
                                  impact_version=preview['impactVersion'])
        self.assertEqual(contract.status, Contract.Status.CANCELLED)
        self.assertEqual(contract.mod_requests.get().status, 'CANCELLED')
        self.assertFalse(ContractFreeze.objects.filter(contract=contract, unfrozen_at=None).exists())

    def test_termination_requires_matching_preview(self):
        contract = self._posted_contract()
        with self.assertRaises(engine.ContractConflict):
            engine.terminate_contract(contract, user=self.user, reason='测试', impact_version='old')
        preview = engine.termination_preview(contract, self.user)
        engine.terminate_contract(contract, user=self.user, reason='测试',
                                  impact_version=preview['impactVersion'])
        self.assertEqual(contract.status, Contract.Status.CANCELLED)

    def test_negative_reversal_needs_explicit_confirmation(self):
        first = self._posted_contract()
        second = Contract.objects.create(contract_type_key='purchase', parties=first.parties,
                                         created_by=self.user.pk, status=Contract.Status.PENDING_EXEC,
                                         unified_number='TERM-FY0-00002')
        with mock.patch.object(engine, 'load_contract_module', return_value=_FakeModule), \
                mock.patch.object(_FakeModule, 'apply', return_value=[Effect.sub('buyer', 'cash', 150)]):
            engine.execute_and_post(second, operator=self.user)
        preview = engine.termination_preview(first, self.user)
        self.assertTrue(preview['negativeImpact'])
        with self.assertRaisesMessage(engine.ContractError, '负余额'):
            engine.terminate_contract(first, user=self.user, reason='撤销', impact_version=preview['impactVersion'])
        self.assertEqual(CompanyFieldValue.objects.get(field_key='cash').value, 0)
        engine.terminate_contract(first, user=self.user, reason='撤销', impact_version=preview['impactVersion'],
                                  confirm_negative=True)
        self.assertEqual(CompanyFieldValue.objects.get(field_key='cash').value, -50)

    def test_preview_restores_balances_and_version(self):
        contract = self._posted_contract()
        version = contract.action_version
        preview = engine.termination_preview(contract, self.user)
        self.assertFalse(preview['partial'])
        self.assertEqual([(row['before'], row['after']) for row in preview['changes']], [(150, 100)])
        contract.refresh_from_db()
        self.assertEqual(contract.action_version, version)
        self.assertEqual(CompanyFieldValue.objects.get(field_key='cash').value, 150)
        engine.terminate_contract(contract, user=self.user, reason='测试')
        self.assertEqual(CompanyFieldValue.objects.get(field_key='cash').value, 100)

    def test_manager_request_freezes_only_cash_until_approved(self):
        contract = self._posted_contract()
        manager = User.objects.create_user(username='applicant', email='applicant@example.test')
        CompetitionMembership.objects.create(
            user=manager, competition=self.competition, identity=CompetitionMembership.Identity.ADMIN,
            managed_companies=[self.company.pk])
        with self.assertRaises(engine.ContractError):
            engine.terminate_contract(contract, user=self.user, reason=' ')
        self.assertTrue(engine.termination_preview(contract, manager)['partial'])
        engine.terminate_contract(contract, user=manager, reason='双方解除')
        self.assertEqual(contract.status, Contract.Status.TERM_REVIEW)
        self.assertEqual(CompanyFieldValue.objects.get(field_key='cash').value, 150)
        engine.assert_field_writable(self.company.pk, 'stock')
        with self.assertRaises(engine.ContractError):
            engine.assert_field_writable(self.company.pk, 'cash')
        version = contract.action_version
        with self.assertRaises(engine.ContractError):
            engine.review_termination(contract, user=manager, approve=True, note='', expected_version=version)
        engine.review_termination(contract, user=self.user, approve=False, note='驳回', expected_version=version)
        self.assertEqual(contract.status, Contract.Status.POSTED)
        engine.assert_field_writable(self.company.pk, 'cash')
        engine.terminate_contract(contract, user=manager, reason='重新申请')
        with self.assertRaises(engine.ContractConflict):
            engine.review_termination(contract, user=self.user, approve=True, note='', expected_version=version)
        engine.review_termination(contract, user=self.user, approve=True, note='通过',
                                  expected_version=contract.action_version)
        self.assertEqual(contract.status, Contract.Status.CANCELLED)
        self.assertEqual(contract.cancel_reason, '重新申请')
        self.assertEqual(CompanyFieldValue.objects.get(field_key='cash').value, 100)
        self.assertEqual(contract.versions.count(), 1)
        engine.assert_field_writable(self.company.pk, 'cash')

    def test_terminate_posted_contract_rolls_back_values(self):
        contract = self._posted_contract()
        self.assertEqual(contract.status, Contract.Status.POSTED)
        cash = CompanyFieldValue.objects.get(
            company=self.company, field_key='cash', fiscal_year__isnull=True)
        self.assertEqual(float(cash.value), 150.0)

        engine.terminate_contract(contract, user=self.user, reason='比赛改规则')

        self.assertEqual(contract.status, Contract.Status.CANCELLED)
        self.assertEqual(contract.cancel_reason, '比赛改规则')
        self.assertEqual(contract.cancelled_by_username, 'term_user')
        self.assertIsNotNone(contract.cancelled_at)
        cash.refresh_from_db()
        self.assertEqual(float(cash.value), 100.0)   # 已回滚
        # 效果行保留（审计不可删）
        self.assertEqual(ContractFieldEffect.objects.filter(contract=contract).count(), 1)

    def test_terminate_releases_freeze(self):
        contract = self._posted_contract()
        ContractFreeze.objects.create(
            contract=contract, company=self.company, field_key=engine.ALL_FIELDS,
            reason='修改中')
        engine.terminate_contract(contract, user=self.user, reason='终止测试')
        freeze = ContractFreeze.objects.get(contract=contract)
        self.assertIsNotNone(freeze.unfrozen_at)

    def test_double_terminate_rejected(self):
        contract = self._posted_contract()
        engine.terminate_contract(contract, user=self.user, reason='终止测试')
        with self.assertRaises(engine.ContractError) as caught:
            engine.terminate_contract(contract, user=self.user, reason='终止测试')
        self.assertIn('已终止', str(caught.exception))

    def test_terminate_draft_contract(self):
        contract = Contract.objects.create(
            contract_type_key='purchase', name='草稿终止',
            status=Contract.Status.DRAFT,
            parties=[{'role': 'buyer', 'companyId': self.company.id, 'confirmOrder': 0}],
            inputs={}, unified_number='', round_no=0, created_by=self.user.id)
        engine.terminate_contract(contract, user=self.user, reason='不要了')
        self.assertEqual(contract.status, Contract.Status.CANCELLED)

    def test_terminate_tolerates_missing_creator(self):
        """created_by 可能是占位 ID（历史导入）：通知前先过滤真实账号。"""
        contract = self._posted_contract()
        contract.created_by = 999999
        contract.save(update_fields=['created_by'])
        engine.terminate_contract(contract, user=self.user, reason='清理占位账号')
        self.assertEqual(contract.status, Contract.Status.CANCELLED)

    def test_terminated_contract_excluded_from_ledger_chain(self):
        from apps.competition.contracts import ledger

        contract = self._posted_contract()
        self.assertTrue(ledger.field_chain(self.company.id, 'cash')['nodes'])
        engine.terminate_contract(contract, user=self.user, reason='终止测试')
        # 终止后回滚：已取消合同不再作为生效链节点，但审计记录仍在效果审计中。
        chain = ledger.field_chain(self.company.id, 'cash')
        self.assertEqual(chain['nodes'], [])
        self.assertEqual(float(chain['currentValue']), 100.0)
        self.assertEqual(float(chain['replayValue']), 100.0)
        effects = ledger.annotate_effects(contract)
        self.assertTrue(effects)
        self.assertTrue(all(not item['isCurrent'] for item in effects))
        self.assertTrue(all(item['roundStatus'] == 'ROLLED_BACK' for item in effects))
