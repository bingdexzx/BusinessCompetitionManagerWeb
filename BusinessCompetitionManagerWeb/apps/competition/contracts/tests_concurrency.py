"""使用独立 PostgreSQL 连接，验证合同提交与资源检查的先后顺序。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fiscal import services as fiscal
from apps.competition.industries.models import CompanyFieldValue
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db
from plugins_runtime.api import Effect

from . import engine
from .models import Contract

ALIAS = register_competition_db('comp_contract_concurrency')


class Purchase:
    PARTY_ROLES = [{'role': 'buyer'}, {'role': 'seller'}]
    INPUT_SCHEMA = []

    @staticmethod
    def check(context):
        return [key for key in ('cash', 'stock', 'capacity')
                if context.company_field('buyer', key) < 80]

    @staticmethod
    def apply(context):
        return [Effect.sub('buyer', key, 80) for key in ('cash', 'stock', 'capacity')]


class ConcurrentContracts(TransactionTestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.cid = Competition.objects.create(name='并发', code='CC', db_name=ALIAS).pk
        ctx.set_competition_context(self.cid, ALIAS)
        self.addCleanup(ctx.clear_request_context)
        self.user = get_user_model().objects.create_user(
            username='operator', email='operator@example.test', is_superuser=True)
        self.buyer = Company.objects.create(name='采购方')
        self.seller = Company.objects.create(name='供应方')
        for key in ('cash', 'stock', 'capacity'):
            CompanyFieldValue.objects.create(company=self.buyer, field_key=key, value=100)
        self.enterContext(patch.object(engine, 'load_contract_module', return_value=Purchase))

    def contract(self, number, status='EXEC_FAILED', reverse=False):
        parties = [{'role': 'buyer', 'companyId': self.buyer.pk},
                   {'role': 'seller', 'companyId': self.seller.pk}]
        return Contract.objects.create(
            contract_type_key='purchase', created_by=self.user.pk, status=status,
            unified_number=number, parties=parties[::-1] if reverse else parties)

    def worker(self, fn):
        ctx.set_competition_context(self.cid, ALIAS)
        try:
            with connections[ALIAS].cursor() as cursor:
                cursor.execute("SET lock_timeout = '8s'")
            return fn()
        except engine.ContractError as exc:
            return type(exc)
        finally:
            connections.close_all()
            ctx.clear_request_context()

    def race(self, fn, contracts):
        barrier = Barrier(2, timeout=10)

        def run(pk):
            contract = Contract.objects.get(pk=pk)
            barrier.wait()
            fn(contract)
            return 'ok'

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.worker, lambda pk=c.pk: run(pk)) for c in contracts]
            return [job.result(timeout=20) for job in jobs]

    def test_conflicting_retries_check_latest_values_in_reverse_party_order(self):
        contracts = [self.contract('A'), self.contract('B', reverse=True)]
        results = self.race(lambda c: engine.retry_execute(c, user=self.user), contracts)
        self.assertCountEqual(results, ['ok', engine.CheckFailedError])
        self.assertCountEqual(Contract.objects.values_list('status', flat=True), ['POSTED', 'EXEC_FAILED'])
        self.assertEqual(list(CompanyFieldValue.objects.filter(company=self.buyer)
                              .values_list('value', flat=True)), [20, 20, 20])

    def test_repeated_signature_cannot_advance_next_party(self):
        contract = self.contract('', 'PENDING_PARTY')
        version = contract.action_version
        results = self.race(lambda c: engine.confirm_party(c, user=self.user, expected_version=version),
                            [contract, contract])
        self.assertCountEqual(results, ['ok', engine.ContractConflict])
        contract.refresh_from_db()
        self.assertEqual(contract.pending_party_index, 1)
        self.assertEqual(contract.confirmations.count(), 1)

    def test_simultaneous_modifications_only_freeze_once(self):
        contracts = [self.contract('A', 'POSTED'), self.contract('B', 'POSTED', reverse=True)]
        results = self.race(lambda c: engine.request_modify(c, user=self.user, reason='调整'), contracts)
        self.assertCountEqual(results, ['ok', engine.ContractError])
        self.assertEqual(Contract.objects.filter(status='MOD_APPLYING').count(), 1)

    def test_fiscal_transition_and_execution_exclude_each_other(self):
        contract = self.contract('A')
        with ThreadPoolExecutor(max_workers=1) as pool:
            with engine.comp_atomic():
                fiscal._lock_fiscal_transition()
                result = pool.submit(self.worker, lambda: engine.retry_execute(
                    contract, user=self.user)).result(timeout=10)
                self.assertIs(result, engine.ContractError)
            with engine.comp_atomic():
                engine._posting_year(contract)
                with self.assertRaisesRegex(fiscal.FiscalError, '正在开启或结束'):
                    pool.submit(self.worker, lambda: fiscal.close_fiscal_year(user=self.user)).result(timeout=10)
