"""多角色办赛验收。仅使用 Django 测试数据库和临时媒体目录。"""

import os
import runpy
import secrets
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.backends.signals import connection_created
from django.test import TransactionTestCase, override_settings
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.common import context as ctx
from apps.common.testing import repo_root, temporary_dir
from apps.competition import provisioning
from apps.competition.industries.models import CompanyFieldValue
from apps.competition.stock.models import StockHolding
from apps.competition.stock.scheduling import run_due
from apps.global_.jobs.services import run_pending
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

BROWSER = os.getenv('GIPFEL_BROWSER_E2E') == '1'
ALIAS = register_competition_db('comp_lifecycle_browser' if BROWSER else 'comp_lifecycle')


class CompetitionLifecycleTests(TransactionTestCase):
    databases = {'default', ALIAS}

    def setUp(self):
        self.addCleanup(ctx.clear_request_context)
        self.work = self.enterContext(temporary_dir('lifecycle_'))
        self.enterContext(override_settings(MEDIA_ROOT=str(self.work / 'media')))
        # 两个库已由测试运行器建表。禁止创建、迁移或清理真实 comp_<id>。
        self.enterContext(patch.object(provisioning, 'competition_db_name', return_value=ALIAS))
        self.enterContext(patch.object(provisioning, 'database_exists', return_value=True))
        self.enterContext(patch.object(provisioning, 'create_competition_database',
                                       side_effect=provisioning._seed_default_data_schema))
        self.password = secrets.token_urlsafe(18) + 'aA1!'
        self.clients = {}
        for name in ('director', 'manager', 'buyer', 'seller', 'mate'):
            get_user_model().objects.create_user(
                username=name, password=self.password, email=f'{name}@example.test',
                is_superuser=name == 'director')
            client = APIClient(HTTP_HOST='127.0.0.1')
            login = client.post('/api/auth/login', {'username': name, 'password': self.password},
                                format='json')
            self.assertEqual(login.status_code, 200, name)
            client.credentials(HTTP_AUTHORIZATION='Bearer ' + login.json()['access'])
            self.clients[name] = client

    def api(self, path, data=None, *, who='director', status=None, method=None):
        url = '/api' + path if path.startswith('/') else f'/api/competitions/{self.cid}/{path}'
        method = method or ('get' if data is None else 'post')
        client = self.clients[who]
        response = (getattr(client, method)(url) if data is None else
                    client.post(url, data, format='multipart' if 'file' in data else 'json'))
        self.assertIn(response.status_code, (status,) if status else (200, 201),
                      f'{who} {method} {url}: {response.content[:600].decode(errors="replace")}')
        return response.json() if response.content else None

    def transition(self, target):
        self.assertEqual(self.api('transition', {'target': target})['status'], target)

    def trade(self):
        stock = self.api('stock/stocks', {'code': 'TRADE', 'name': '交易股份', 'totalShares': 10000,
                                          'initPrice': 10, 'initNetProfit': 5000, 'industryPe': 12})
        accounts = {}
        for user in ('buyer', 'seller'):
            accounts[user] = self.api('stock/accounts', {
                'ownerType': 'USER', 'userId': self.api('/me', who=user)['id'],
                'name': user + '交易账户', 'cashBalance': 5000,
            })['id']
        # 撮合的前置持仓。委托、撮合和查询均走真实业务接口。
        StockHolding.objects.using(ALIAS).create(
            stock_id=stock['id'], funds_account_id=accounts['seller'], shares=100, cost_price=10)
        order = {'code': 'TRADE', 'price': 10, 'quantity': 40, 'side': 'BUY',
                 'fundsAccountId': accounts['buyer']}
        self.api('stock/orders', order, who='seller', status=403)
        self.api('stock/orders', order, who='buyer', status=201)
        self.api('stock/orders', {**order, 'side': 'SELL', 'fundsAccountId': accounts['seller']},
                 who='seller', status=201)
        # 只撮合两名参赛者，避免随机做市订单与验收委托抢成交。
        advanced = self.api('stock/round/advance', {'marketMaker': {'enabled': False}})
        self.assertEqual(advanced['advanced'], 1, advanced)
        for user, cash, shares in [('buyer', 4600, 40), ('seller', 5400, 60)]:
            data = self.api('stock/sync', who=user)
            self.assertEqual([o['status'] for o in data['orders']], ['FILLED'])
            self.assertEqual([float(a['cashBalance']) for a in data['accounts']], [cash])
            self.assertEqual([float(h['shares']) for h in data['holdings']], [shares])

    def run_browser(self):
        from daphne.server import Server, reactor
        from BusinessCompetitionManagerWeb.asgi import application

        frontend = repo_root() / 'BusinessCompetitionManagerWebFrontend'
        self.assertTrue((frontend / 'dist/index.html').exists(), '请先运行 npm run build')
        ready = threading.Event()
        # 页面、API 和 WebSocket 由同一回环端口提供，不拦截浏览器网络请求。
        self.enterContext(override_settings(ROOT_URLCONF='apps.competition.lifecycle_urls'))
        server = Server(application=application, endpoints=['tcp:port=0:interface=127.0.0.1'],
                        signal_handlers=False, ready_callable=ready.set)
        # 浏览器关页可能取消尚未发出 request_finished 的请求。Django 主线程
        # 看不到 ASGI 请求线程的连接，只跟踪本次临时服务实际打开的测试库连接。
        owner = threading.get_ident()
        opened = {}

        def remember_connection(sender, connection, **kwargs):
            if threading.get_ident() != owner and connection.alias in self.databases:
                opened[id(connection)] = connection

        connection_created.connect(remember_connection)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            self.assertTrue(ready.wait(15), 'Daphne 未就绪')
            host, port = server.listening_addresses[0]
            env = dict(os.environ, GIPFEL_E2E_ORIGIN=f'http://{host}:{port}',
                       GIPFEL_E2E_PASSWORD=self.password, GIPFEL_E2E_CID=str(self.cid))
            with ThreadPoolExecutor(max_workers=1) as pool:
                browser = pool.submit(subprocess.run, [
                    'node', 'node_modules/@playwright/test/cli.js', 'test',
                    '--config=e2e/lifecycle.config.ts',
                ], cwd=frontend, env=env, timeout=130, check=True)
                # 页面提交的任务需要 worker，主测试线程只消费本次测试库的队列。
                while not wait([browser], timeout=0.5).done:
                    run_due()
                    run_pending()
                browser.result()
        finally:
            # 先等断开连接的回调和最后的列表刷新完结，避免中断仍在用库的请求。
            def stop_when_idle(attempts=50):
                if server.connections and attempts:
                    reactor.callLater(0.1, stop_when_idle, attempts - 1)
                else:
                    server.stop()

            reactor.callFromThread(stop_when_idle)
            thread.join(timeout=10)
            connection_created.disconnect(remember_connection)
            self.assertFalse(thread.is_alive(), '临时 ASGI 服务未正常停止')
            for connection in opened.values():
                if connection.connection is not None:
                    connection.inc_thread_sharing()
                    try:
                        connection.close()
                    finally:
                        connection.dec_thread_sharing()

    def test_two_teams_from_creation_to_awards(self):
        firm = self.api('/firms', {'name': '验收商社'})
        self.cid = self.api('/competitions', {
            'name': '多角色验收赛', 'code': 'E2E', 'hostFirmIds': [firm['id']],
        })['id']
        sample = runpy.run_path(str(repo_root() / 'scripts/make_sample_package.py'))
        archive = sample['build'](self.work)
        self.api('package', {'file': SimpleUploadedFile(
            'sample.zip', archive.read_bytes(), content_type='application/zip')}, status=201)
        self.transition('ENROLLING')
        invite = self.api('invites', {'identity': 'PLAYER', 'maxUses': 3})
        for user in ('buyer', 'seller', 'mate'):
            self.api('/invites/redeem', {'code': invite['code']}, who=user, status=201)
        companies = {}
        for user, name in [('buyer', '甲方'), ('seller', '乙方')]:
            team = self.api('teams', {'name': name + '队', 'industryChoice': ['manufacturer']},
                            who=user)
            if user == 'seller':
                join = self.api(f"teams/{team['id']}/join-codes", {'maxUses': 1}, who=user)
                joined = self.api('teams/join', {'code': join['code']}, who='mate')
                self.assertEqual(len(joined['members']), 2)
            assigned = self.api(f"teams/{team['id']}/company", {
                'companyName': name + '公司', 'industryKey': 'manufacturer'})
            companies[user] = assigned['companyId']
        self.api('members', {'username': 'manager', 'identity': 'ADMIN',
                             'managedCompanies': list(companies.values())})
        self.transition('RUNNING')
        self.api('fiscal-years/open', {}, who='buyer', status=403)
        self.assertEqual(self.api('fiscal-years/open', {})['year'], 0)
        self.api('fiscal-years/open', {}, status=400)

        contract = {
            'name': '验收借款', 'contractTypeKey': 'loan',
            'parties': [{'role': 'lender', 'companyId': companies['buyer']},
                        {'role': 'borrower', 'companyId': companies['seller']}],
            'inputs': {'principal': 500, 'rate': 0},
        }
        self.api('contracts', contract, who='buyer', status=403)
        draft = self.api('contracts', contract, who='manager')
        path = f"contracts/{draft['id']}"
        pending = self.api(path + '/submit', {'actionVersion': draft['actionVersion']}, who='manager')
        self.assertEqual(pending['status'], 'PENDING_PARTY')
        confirm = {'actionVersion': pending['actionVersion']}
        first = self.api(path + '/confirm', confirm, who='manager')
        self.api(path + '/confirm', confirm, who='manager', status=409)
        posted = self.api(path + '/confirm', {'actionVersion': first['actionVersion']}, who='manager')
        self.assertEqual(posted['status'], 'POSTED', posted)
        self.assertTrue(posted['unifiedNumber'])
        cash = dict(CompanyFieldValue.objects.using(ALIAS).filter(
            fiscal_year__year=0, field_key='cash').values_list('company_id', 'value'))
        self.assertEqual(cash, {companies['buyer']: 99500, companies['seller']: 100500})
        self.assertEqual(CompanyFieldValue.objects.using(ALIAS).get(
            fiscal_year__year=0, company_id=companies['seller'], field_key='loan').value, 500)

        self.trade()
        self.api('stock/stocks', {'code': 'E2E', 'name': '验收股份', 'totalShares': 10000,
                                  'initPrice': 10, 'initNetProfit': 5000, 'industryPe': 12})
        spare = self.api('stock/accounts', {
            'ownerType': 'USER', 'userId': self.api('/me', who='buyer')['id'],
            'name': '验收备用账户', 'cashBalance': 0,
        })
        self.assertIn('E2E', [s['code'] for s in self.api('stock/sync', who='buyer')['stocks']])
        self.api('stock/stocks/E2E', method='delete', who='buyer', status=403)
        if not BROWSER:
            self.assertEqual(self.api('fiscal-years/close', {})['status'], 'CLOSED')
            self.transition('SETTLING')
        self.api('settlement/run', {}, status=400)
        self.api('settlement/config', {'name': '期末现金', 'fieldKey': 'cash',
                                       'aggregation': 'LATEST', 'weight': 1})
        self.api('settlement/preview', {}, who='buyer', status=403)
        preview = self.api('settlement/preview', {})['entries']
        self.assertEqual([(e['companyId'], e['score']) for e in preview],
                         [(companies['seller'], 100), (companies['buyer'], 0)])
        award = self.api('settlement/config', {'kind': 'award', 'name': '优胜团队',
                                              'awardKind': 'COLLECTIVE', 'medalLevel': '一等奖'})
        if BROWSER:
            self.run_browser()
        else:
            self.api('stock/stocks/E2E', method='delete')
            self.api(f"stock/accounts/{spare['id']}", method='delete')
            self.api('jobs', {'kind': 'SETTLEMENT'})
            run_pending()
            self.api('awards/grants', {'awardId': award['id'], 'companyId': companies['seller']})
        synced = self.api('stock/sync', who='buyer')
        self.assertEqual([s['code'] for s in synced['stocks']], ['TRADE'])
        self.assertEqual([a['name'] for a in synced['accounts']], ['buyer交易账户'])
        jobs = self.api('jobs')
        self.assertEqual([job['kind'] for job in jobs], ['SETTLEMENT'])
        job = jobs[0]
        complete = self.api(f"jobs/{job['id']}")
        self.assertEqual(complete['status'], 'SUCCESS', complete)
        self.assertEqual(self.api('settlement/result')['entries'], preview)
        report = self.clients['director'].get(f'/api/competitions/{self.cid}/settlement/export')
        self.assertEqual(report.status_code, 200)
        sheet = load_workbook(BytesIO(report.content)).active
        self.assertEqual([cell.value for cell in sheet[2]], [1, '乙方公司', 100, 100])
        self.transition('CLOSED')
        for user in ('seller', 'mate'):
            records = self.api('/me/awards', who=user)
            self.assertEqual([r['awardName'] for r in records], ['优胜团队'])
            self.assertEqual(records[0]['competitionId'], self.cid)
            self.assertTrue(records[0]['medalId'])
        self.assertEqual(self.api('/me/awards', who='buyer'), [])
        summary = self.api('rollback')
        self.assertEqual((summary['contracts'], summary['fiscalYears'],
                          summary['settlements'], summary['grants']), (1, 1, 1, 1))
