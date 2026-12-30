"""端到端冒烟：组队/激活码 → 合同状态机 → 修改流程 → 财年/补录 → 结算/奖牌
→ 数据管理 → 股票管理 → 站内信/权限。

运行：.venv\\Scripts\\python.exe scripts\\smoke_full.py
（会真实写开发库与比赛库；用 scripts\\cleanup_smoke.py 清理冒烟残留）
"""

import json
import os
import sys
import tempfile

from pathlib import Path
from urllib.parse import quote

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'BusinessCompetitionManagerWeb.settings')
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'BusinessCompetitionManagerWeb'))

import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import Client  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))
from make_sample_package import build as build_sample  # noqa: E402

User = get_user_model()
results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(('  [PASS] ' if ok else '  [FAIL] ') + name + (f' — {detail}' if detail else ''))
    return ok


def post(client, url, payload, auth, raw=False):
    if '/contracts/' in url and url.endswith(('/confirm', '/reject', '/modify/review', '/backfill/review')):
        detail = url.split('/contracts/')[0] + '/contracts/' + url.split('/contracts/')[1].split('/')[0]
        current = client.get(detail, **auth)
        if current.status_code == 200:
            payload = {**payload, 'actionVersion': current.json()['actionVersion']}
    resp = client.post(url, data=json.dumps(payload), content_type='application/json', **auth)
    return resp if raw else (resp.json() if resp.content else {})


def cleanup_previous():
    """清理上轮冒烟残留（比赛 + 比赛库），保证脚本可重复运行。"""
    from django.db import connections

    from apps.global_.competitions.models import Competition
    from apps.global_.packages.importer import _drop_database

    for comp in Competition.objects.filter(name='全流程冒烟赛'):
        db_name = comp.db_name
        comp.delete()  # 级联清掉成员/队伍/激活码/比赛包登记
        if db_name:
            connections.close_all()
            try:
                _drop_database(db_name)
            except Exception as exc:  # noqa: BLE001
                print(f'  [warn] drop {db_name}: {exc}')


def main():
    tmp_root = Path(tempfile.mkdtemp(prefix='gipfel_full_'))
    cleanup_previous()
    call_command('bootstrap_superadmin', 'full_admin', password=os.getenv('SMOKE_PASSWORD') or '', verbosity=0)
    for username in ('full_p1', 'full_p2', 'full_p3'):
        user, _ = User.objects.get_or_create(username=username, defaults={
            'email': f'{username}@smoke.local', 'display_name': username})
        user.set_password('Player12345!')
        user.save()

    client = Client()

    def login(username, password):
        resp = post(client, '/api/auth/login', {'username': username, 'password': password}, {})
        return {'HTTP_AUTHORIZATION': f'Bearer {resp.get("access", "")}'}

    admin = login('full_admin', 'FullAdmin12345!')
    p1 = login('full_p1', 'Player12345!')
    p2 = login('full_p2', 'Player12345!')
    p3 = login('full_p3', 'Player12345!')

    # ================================================== M2：组队 / 激活码
    print('\n== M2 账号与组队 ==')
    resp = client.post('/api/firms', data=json.dumps({'name': '冒烟商社'}),
                       content_type='application/json', **admin)
    firm_id = resp.json().get('id')
    check('创建商社', resp.status_code in (200, 201), f'id={firm_id}')

    resp = client.post('/api/competitions', data=json.dumps(
        {'name': '全流程冒烟赛', 'code': 'SMOKE', 'location': '线上', 'hostFirmIds': [firm_id]}),
        content_type='application/json', **admin)
    cid = resp.json().get('id')
    check('创建比赛（含比赛代码）', resp.status_code == 201 and resp.json().get('code') == 'SMOKE')

    # 导入示例比赛包（合同/产业插件）
    zip_path = build_sample(tmp_root)
    upload = SimpleUploadedFile('sample.zip', zip_path.read_bytes(), content_type='application/zip')
    resp = client.post(f'/api/competitions/{cid}/package', {'file': upload}, **admin)
    check('导入比赛包', resp.status_code == 201, f'status={resp.status_code}')

    # 激活码加入比赛
    resp = post(client, f'/api/competitions/{cid}/invites',
                {'identity': 'PLAYER', 'maxUses': 10}, admin, raw=True)
    invite_code = resp.json().get('code')
    check('生成激活码', resp.status_code == 201 and bool(invite_code), invite_code)
    for token, name in ((p1, 'p1'), (p2, 'p2'), (p3, 'p3')):
        resp = post(client, '/api/invites/redeem', {'code': invite_code}, token, raw=True)
        check(f'激活码加入比赛（{name}）', resp.status_code == 201, str(resp.status_code))

    # 组队 + 组队码
    resp = post(client, f'/api/competitions/{cid}/teams',
                {'name': '一队', 'industryChoice': ['manufacturer'],
                 'industryAdjustAccepted': ['manufacturer']}, p1, raw=True)
    team1 = resp.json()
    check('队长建队（产业志愿）', resp.status_code == 201, f'id={team1.get("id")}')
    resp = post(client, f'/api/competitions/{cid}/teams/{team1["id"]}/join-codes',
                {'maxUses': 5}, p1, raw=True)
    join_code = resp.json().get('code')
    check('生成组队码', resp.status_code == 201 and bool(join_code), join_code)
    resp = post(client, f'/api/competitions/{cid}/teams/join', {'code': join_code}, p2, raw=True)
    check('组队码完成组队', resp.status_code == 201 and len(resp.json().get('members', [])) == 2)

    resp = post(client, f'/api/competitions/{cid}/teams',
                {'name': '二队', 'industryChoice': ['manufacturer']}, p3, raw=True)
    team2 = resp.json()
    check('队长建队（二队）', resp.status_code == 201)

    # 管理员手动调整产业 → 创建公司 + 初始值
    for tid in (team1['id'], team2['id']):
        resp = client.patch(f'/api/competitions/{cid}/teams/{tid}/industry',
                            data=json.dumps({'industryFinal': 'manufacturer'}),
                            content_type='application/json', **admin)
    check('管理员调整产业并建档公司', all(
        t.get('industryFinal') == 'manufacturer' for t in
        (client.get(f'/api/competitions/{cid}/teams', **admin).json())), '')

    companies = client.get(f'/api/competitions/{cid}/companies', **admin).json()
    comp1 = next((c for c in companies if c['teamId'] == team1['id']), None)
    comp2 = next((c for c in companies if c['teamId'] == team2['id']), None)
    check('公司映射（一队一公司）', bool(comp1 and comp2), f'{comp1} / {comp2}')

    table = client.get(f'/api/competitions/{cid}/companies/{comp1["id"]}/tables/finance', **p1).json()
    cash = next((f for f in table.get('fields', []) if f['key'] == 'cash'), {})
    check('产业初始值（cash=100000）', cash.get('values', {}) and 100000 in cash['values'].values(),
          str(cash.get('values')))

    # ================================================== M3：合同核心
    print('\n== M3 合同核心 ==')
    resp = post(client, f'/api/competitions/{cid}/fiscal-years/open', {}, admin, raw=True)
    fy1 = resp.json()
    check('开启财年 FY1', resp.status_code == 201 and fy1.get('year') == 1, str(fy1))

    resp = post(client, f'/api/competitions/{cid}/contracts', {
        'contractTypeKey': 'purchase', 'name': '冒烟采购 1',
        'parties': [{'role': 'buyer', 'companyId': comp1['id']},
                    {'role': 'seller', 'companyId': comp2['id']}],
        'inputs': {'product': 'p1', 'quantity': 10, 'unitPrice': 5},
    }, p1, raw=True)
    contract = resp.json()
    check('创建合同草稿（T1）', resp.status_code == 201 and contract.get('status') == 'DRAFT',
          f'id={contract.get("id")}')

    # 合同增量同步（updatedAfter 游标）
    delta = client.get(
        f'/api/competitions/{cid}/contracts?updatedAfter=2020-01-01T00:00:00Z', **p1).json()
    check('合同增量同步（命中变更）', delta.get('mode') == 'delta'
          and any(d.get('id') == contract.get('id') for d in delta.get('items', [])),
          f"{len(delta.get('items', []))} 条")
    empty = client.get(
        '/api/competitions/%d/contracts?updatedAfter=%s'
        % (cid, quote(delta['serverTime'], safe='')), **p1).json()
    check('增量同步空变更（游标生效）', empty.get('mode') == 'delta'
          and len(empty.get('items', [])) == 0,
          f"{len(empty.get('items', []))} 条")
    cid_contract = contract['id']

    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/submit', {}, p1, raw=True)
    check('提交草稿 + 检查（T2）', resp.status_code == 200
          and resp.json().get('status') == 'PENDING_PARTY', str(resp.status_code))

    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/confirm', {}, p1, raw=True)
    check('甲方确认（T3）', resp.status_code == 200 and resp.json().get('pendingPartyIndex') == 1,
          str(resp.json().get('pendingPartyIndex')))
    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/confirm', {}, p3, raw=True)
    data = resp.json()
    check('乙方确认 → 自动编号 + 自动执行 + 落账（T4/T5）',
          resp.status_code == 200 and data.get('status') == 'POSTED', str(data.get('status')))
    check('统一编号格式（D13）', (data.get('unifiedNumber') or '').startswith('PO-SMOKE-FY1-'),
          data.get('unifiedNumber'))

    detail = client.get(f'/api/competitions/{cid}/contracts/{cid_contract}', **p1).json()
    timeline = detail.get('timeline', [])
    confirms = [t for t in timeline if t['type'] == 'CONFIRM']
    check('确认时间线（谁/何时，§14.6）', len(confirms) == 2
          and all(c['actor'] for c in confirms), str(confirms))
    field_nodes = [t for t in timeline if t['type'] == 'FIELD']
    check('时间线字段操作为中文', bool(field_nodes)
          and all('增加' in t['title'] or '减少' in t['title'] or '设置' in t['title']
                  for t in field_nodes), field_nodes[0]['title'] if field_nodes else '无')
    effects = client.get(f'/api/competitions/{cid}/contracts/{cid_contract}/effects', **p1).json()
    check('不可变效果审计（3 条）', len(effects) == 3 and all(e['roundNo'] == 0 for e in effects),
          str(len(effects)))

    table = client.get(f'/api/competitions/{cid}/companies/{comp1["id"]}/tables/finance', **p1).json()
    cash = next((f for f in table['fields'] if f['key'] == 'cash'), {})
    check('落账改写买方现金（-50）', 99950 in cash['values'].values(), str(cash['values']))

    logs = client.get(f'/api/competitions/{cid}/logs/fields?contractId={cid_contract}', **admin).json()
    check('字段日志（CONTRACT_POST）', logs.get('total', 0) >= 3
          and any(i['source'] == 'CONTRACT_POST' for i in logs['items']), str(logs.get('total')))

    # 冻结守卫：被冻结合同字段拒绝其他途径修改
    resp = client.patch(f'/api/competitions/{cid}/companies/{comp1["id"]}/fields',
                        data=json.dumps({'fieldKey': 'cash', 'value': 1}),
                        content_type='application/json', **admin)
    check('冻结字段拒绝手工修改（§7.4）', resp.status_code == 400, str(resp.status_code))
    resp = client.patch(f'/api/competitions/{cid}/companies/{comp1["id"]}/fields',
                        data=json.dumps({'fieldKey': 'capacity', 'value': 12}),
                        content_type='application/json', **admin)
    check('未冻结字段可手工修改', resp.status_code == 200, str(resp.status_code))

    # ================================================== M4：修改流程
    print('\n== M4 修改申请（T6–T10） ==')
    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/request-modify',
                {'reason': '数量录入错误'}, p1, raw=True)
    check('T6 申请修改（理由必填）', resp.status_code == 201
          and resp.json().get('status') == 'MOD_APPLYING', str(resp.status_code))
    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/request-modify',
                {'reason': ''}, p1, raw=True)
    check('T6 守卫：理由必填被拒', resp.status_code == 400)

    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/modify/review',
                {'action': 'approve'}, admin, raw=True)
    check('T7 超管通过 → 修改中', resp.status_code == 200
          and resp.json().get('status') == 'MOD_EDITING', str(resp.status_code))
    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/modify/other-party',
                {'action': 'approve'}, p3, raw=True)
    check('T8 其他方逐一通过', resp.status_code == 200, str(resp.status_code))
    resp = post(client, f'/api/competitions/{cid}/contracts/{cid_contract}/modify/submit',
                {'inputs': {'product': 'p1', 'quantity': 20, 'unitPrice': 5}}, p1, raw=True)
    data = resp.json()
    check('T9/T10 回滚 + 重检查 + 自动执行 + 重落账', resp.status_code == 200
          and data.get('status') == 'POSTED' and data.get('roundNo') == 1,
          f'status={data.get("status")} round={data.get("roundNo")}')

    # 修改后展示同步：效果按轮次标注、检查记录按轮次留痕
    effects = client.get(f'/api/competitions/{cid}/contracts/{cid_contract}/effects', **p1).json()
    statuses = {e['roundStatus'] for e in effects}
    check('效果标注生效/已回滚轮次', 'ACTIVE' in statuses and 'ROLLED_BACK' in statuses,
          str(statuses))
    detail = client.get(f'/api/competitions/{cid}/contracts/{cid_contract}', **p1).json()
    checks = detail.get('checks') or []
    check('检查记录落库并按轮次回放', len(checks) >= 2
          and any(c['roundStatus'] == 'ACTIVE' for c in checks)
          and any(c['roundStatus'] == 'HISTORY' for c in checks), f'{len(checks)} 条')

    logs = client.get(f'/api/competitions/{cid}/logs/fields?contractId={cid_contract}', **admin).json()
    sources = {i['source'] for i in logs['items']}
    check('回滚与重落账字段日志', 'CONTRACT_ROLLBACK' in sources and 'CONTRACT_REPOST' in sources,
          str(sources))

    # ====== 查账同步：账本重演（需求方场景：上游修改后下游数字自动同步） ======
    print('\n== 查账同步（账本重演） ==')

    def _post_contract(name, qty):
        r = post(client, f'/api/competitions/{cid}/contracts', {
            'contractTypeKey': 'purchase', 'name': name,
            'parties': [{'role': 'buyer', 'companyId': comp1['id']},
                        {'role': 'seller', 'companyId': comp2['id']}],
            'inputs': {'product': 'p1', 'quantity': qty, 'unitPrice': 5},
        }, p1, raw=True)
        c = r.json()
        post(client, f'/api/competitions/{cid}/contracts/{c["id"]}/submit', {}, p1, raw=True)
        post(client, f'/api/competitions/{cid}/contracts/{c["id"]}/confirm', {}, p1, raw=True)
        post(client, f'/api/competitions/{cid}/contracts/{c["id"]}/confirm', {}, p3, raw=True)
        return c

    contract_a = _post_contract('账本A（-200）', 40)   # 99900 → 99700（当时）
    contract_b = _post_contract('账本B（-200）', 40)   # 99700 → 99500（当时）

    def _cash_effect(cid_contract_x):
        rows = client.get(
            f'/api/competitions/{cid}/contracts/{cid_contract_x}/effects', **p1).json()
        return next(e for e in rows if e['fieldKey'] == 'cash' and e['isCurrent'])

    b0 = _cash_effect(contract_b['id'])
    check('合同B 落账当时值（99700→99500）', b0['before'] == 99700 and b0['after'] == 99500,
          f"{b0['before']}→{b0['after']}")

    # 修改合同A：-200 → -100（完整修改流）
    post(client, f'/api/competitions/{cid}/contracts/{contract_a["id"]}/request-modify',
         {'reason': '金额修改'}, p1, raw=True)
    post(client, f'/api/competitions/{cid}/contracts/{contract_a["id"]}/modify/review',
         {'action': 'approve'}, admin, raw=True)
    post(client, f'/api/competitions/{cid}/contracts/{contract_a["id"]}/modify/other-party',
         {'action': 'approve'}, p3, raw=True)
    post(client, f'/api/competitions/{cid}/contracts/{contract_a["id"]}/modify/submit',
         {'inputs': {'product': 'p1', 'quantity': 20, 'unitPrice': 5}}, p1, raw=True)

    b1 = _cash_effect(contract_b['id'])
    check('合同B **重演值自动同步**（99800→99600）',
          b1['replayBefore'] == 99800 and b1['replayAfter'] == 99600,
          f"{b1['replayBefore']}→{b1['replayAfter']}")
    check('合同B 当时值保留为审计（99700→99500）',
          b1['before'] == 99700 and b1['after'] == 99500, f"{b1['before']}→{b1['after']}")

    ledger_b = client.get(
        f'/api/competitions/{cid}/contracts/{contract_b["id"]}/ledger', **p1).json()
    cash_chain = next((c for c in ledger_b.get('chains', []) if c['fieldKey'] == 'cash'), {})
    check('账本链当前值=99600（链条自洽）', cash_chain.get('currentValue') == 99600,
          str(cash_chain.get('currentValue')))
    check('检查依据带重演值（replayBasis）',
          any('replayBasis' in c for c in ledger_b.get('checks', [])), '')

    # ================================================== M4：财年 / 补录
    print('\n== M4 财年与补录 ==')
    resp = post(client, f'/api/competitions/{cid}/fiscal-years/close', {}, admin, raw=True)
    check('结束财年（自动备份）', resp.status_code == 200, str(resp.status_code))
    backups = client.get(f'/api/competitions/{cid}/fiscal-years/{fy1["id"]}/backups', **admin).json()
    check('备份快照（各公司一张）', len(backups) >= 2 and len([b for b in backups if b.get('snapshot')]) >= 2,
          str(len(backups)))

    resp = post(client, f'/api/competitions/{cid}/contracts', {
        'contractTypeKey': 'loan', 'name': '补录贷款', 'isBackfill': True,
        'fiscalYearId': fy1['id'],
        'parties': [{'role': 'lender', 'companyId': comp2['id']},
                    {'role': 'borrower', 'companyId': comp1['id']}],
        'inputs': {'principal': 100, 'rate': 0.05},
    }, p3, raw=True)
    backfill = resp.json()
    check('创建补录合同 → 补录审核（D14）', resp.status_code == 201
          and backfill.get('status') == 'BACKFILL_REVIEW', str(backfill.get('status')))
    resp = post(client, f'/api/competitions/{cid}/contracts/{backfill["id"]}/backfill/review',
                {'action': 'approve'}, admin, raw=True)
    check('补录超管审核通过 → 草稿', resp.status_code == 200
          and resp.json().get('status') == 'DRAFT', str(resp.json().get('status')))

    post(client, f'/api/competitions/{cid}/contracts/{backfill["id"]}/submit', {}, p3, raw=True)
    post(client, f'/api/competitions/{cid}/contracts/{backfill["id"]}/confirm', {}, p3, raw=True)
    resp = post(client, f'/api/competitions/{cid}/contracts/{backfill["id"]}/confirm', {}, p1, raw=True)
    data = resp.json()
    check('补录执行（基准=财年末快照）→ 落账', resp.status_code == 200
          and data.get('status') == 'POSTED', str(data.get('status')))
    logs = client.get(f'/api/competitions/{cid}/logs/fields?contractId={backfill["id"]}', **admin).json()
    sources = {i['source'] for i in logs['items']}
    check('非财年定时器字段自动同步（BACKFILL_SYNC）', 'BACKFILL_SYNC' in sources, str(sources))

    # ================================================== M5：结算 / 奖牌
    print('\n== M5 结算评分与电子奖牌 ==')
    post(client, f'/api/competitions/{cid}/settlement/config',
         {'kind': 'criterion', 'name': '现金', 'fieldKey': 'cash',
          'aggregation': 'SUM', 'weight': 1.0}, admin, raw=True)
    post(client, f'/api/competitions/{cid}/settlement/config',
         {'kind': 'criterion', 'name': '产能', 'fieldKey': 'capacity',
          'aggregation': 'LATEST', 'weight': 0.5}, admin, raw=True)
    post(client, f'/api/competitions/{cid}/settlement/config',
         {'kind': 'award', 'awardLevel': '一等奖', 'rankFrom': 1, 'rankTo': 2}, admin, raw=True)
    resp = post(client, f'/api/competitions/{cid}/settlement/run', {}, admin, raw=True)
    check('开始结算（评分准则计算）', resp.status_code == 201, str(resp.status_code))
    result = client.get(f'/api/competitions/{cid}/settlement/result', **admin).json()
    entries = result.get('entries', [])
    check('结算结果（名次/得分/获奖）', len(entries) >= 2
          and any(e.get('awardLevel') for e in entries), str(entries)[:200])
    resp = client.get(f'/api/competitions/{cid}/settlement/result', **p1)
    check('结算结果仅超管可见（需求方口径）', resp.status_code == 403, str(resp.status_code))
    resp = client.get(f'/api/competitions/{cid}/settlement/config', **p3)
    check('结算配置仅超管可见', resp.status_code == 403, str(resp.status_code))

    awards = client.get('/api/me/awards', **p1).json()
    check('获奖信息同步个人档案', bool(awards) and awards[0].get('medalId'), str(awards)[:200])
    if awards and awards[0].get('medalId'):
        medal = client.get(f'/api/me/medals/{awards[0]["medalId"]}', **p1).json()
        check('电子奖牌在线展示（D12）', bool(medal.get('displayAsset')), medal.get('displayName', ''))
    else:
        check('电子奖牌在线展示（D12）', False, '无奖牌记录')

    # ====== 数据管理（动态类型 + 地图） ======
    print('\n== 数据管理（动态数据 + 地图） ==')
    types_resp = client.get(f'/api/competitions/{cid}/data-model/types', **admin)
    types = {t.get('key'): t for t in (types_resp.json().get('items') or [])}
    check('默认动态数据类型已初始化',
          {'fuels', 'parts', 'products', 'vehicles', 'materials', 'tech_nodes'} <= set(types),
          f'status={types_resp.status_code} keys={sorted(types)}')

    fuel_type = types.get('fuels') or {}
    resp = post(client,
                f'/api/competitions/{cid}/data-model/types/{fuel_type.get("id")}/records',
                {'name': '测试燃料', 'data': {'price_per_liter': 7.5}}, admin, raw=True)
    check('动态数据新增燃料', resp.status_code == 201
          and (resp.json().get('data') or {}).get('price_per_liter') == 7.5,
          f'{resp.status_code} {str(resp.json())[:160]}')
    fuel_record_id = resp.json().get('id')
    rows = client.get(f'/api/competitions/{cid}/basedata/fuels?q=测试燃料', **admin).json()
    target = next((r for r in rows.get('items', []) if r.get('name') == '测试燃料'), None)
    check('兼容列表读取动态记录（camelCase 字段）',
          target is not None and target.get('pricePerLiter') == 7.5,
          str(target)[:200])
    resp = client.delete(f'/api/competitions/{cid}/data-model/records/{fuel_record_id}', **admin)
    check('动态数据删除', resp.status_code == 200, str(resp.status_code))

    # products.parts 关系：动态记录 + 关系链接，兼容接口仍聚合只读 relations
    part_type = types.get('parts') or {}
    product_type = types.get('products') or {}
    resp = post(client,
                f'/api/competitions/{cid}/data-model/types/{part_type.get("id")}/records',
                {'name': '测试零件'}, admin, raw=True)
    part_id = resp.json().get('id')
    check('动态数据新增零件', resp.status_code == 201, str(resp.status_code))
    resp = post(client,
                f'/api/competitions/{cid}/data-model/types/{product_type.get("id")}/records',
                {'name': '测试产品'}, admin, raw=True)
    product_id = resp.json().get('id')
    check('动态数据新增产品', resp.status_code == 201, str(resp.status_code))
    relations = client.get(f'/api/competitions/{cid}/data-model/relations', **admin).json()
    rel = next((r for r in (relations.get('items') or [])
                if r.get('key') == 'products.parts'), None)
    resp = post(client,
                f'/api/competitions/{cid}/data-model/relations/{(rel or {}).get("id")}/links',
                {'fromRecordId': product_id, 'toRecordId': part_id, 'attrs': {'ratio': 2.0}},
                admin, raw=True)
    check('动态关系新增（products.parts ratio=2）', resp.status_code == 201,
          f'{resp.status_code} {str(resp.json())[:160]}')
    body = client.get(f'/api/competitions/{cid}/basedata/products/{product_id}', **admin).json()
    parts_rel = (body.get('relations') or {}).get('parts') or [{}]
    check('兼容只读接口读取动态关系',
          parts_rel[0].get('partId') == part_id
          and parts_rel[0].get('partName') == '测试零件'
          and parts_rel[0].get('ratio') == 2.0,
          str(body)[:200])

    # vehicles.fuel 关系（动态记录连接）
    fuel2_resp = post(client,
                      f'/api/competitions/{cid}/data-model/types/{fuel_type.get("id")}/records',
                      {'name': '载具燃料', 'data': {'price_per_liter': 6}}, admin, raw=True)
    fuel2_id = fuel2_resp.json().get('id')
    vehicle_type = types.get('vehicles') or {}
    resp = post(client,
                f'/api/competitions/{cid}/data-model/types/{vehicle_type.get("id")}/records',
                {'name': '测试载具', 'data': {
                    'fuel_consumption_per_km': 0.3, 'price': 100,
                    'carbon_emission': 1.2}},
                admin, raw=True)
    vehicle_id = resp.json().get('id')
    check('动态数据新增载具', resp.status_code == 201, str(resp.status_code))
    rel = next((r for r in (relations.get('items') or [])
                if r.get('key') == 'vehicles.fuel'), None)
    resp = post(client,
                f'/api/competitions/{cid}/data-model/relations/{(rel or {}).get("id")}/links',
                {'fromRecordId': vehicle_id, 'toRecordId': fuel2_id, 'attrs': {}},
                admin, raw=True)
    check('动态关系新增（vehicles.fuel）', resp.status_code == 201,
          f'{resp.status_code} {str(resp.json())[:160]}')
    body = client.get(f'/api/competitions/{cid}/basedata/vehicles/{vehicle_id}', **admin).json()
    check('兼容只读接口读取载具燃料关联', body.get('fuelId') == fuel2_id, str(body)[:200])

    # 旧固定表写接口已关闭；动态数据由 data-model 接口写入
    resp = post(client, f'/api/competitions/{cid}/basedata/fuels',
                {'name': '旧接口写入', 'pricePerLiter': 1}, admin, raw=True)
    check('旧基础数据写接口已关闭（410）', resp.status_code == 410, str(resp.status_code))

    # 地图四表仍使用 basedata CRUD；节点行字段保持原口径
    resp = post(client, f'/api/competitions/{cid}/basedata/path_types',
                {'name': '测试路径类型'}, admin, raw=True)
    path_type_id = resp.json().get('id')
    resp = post(client, f'/api/competitions/{cid}/basedata/map_node_types',
                {'name': '测试节点类型'}, admin, raw=True)
    node_type_id = resp.json().get('id')
    resp = post(client, f'/api/competitions/{cid}/basedata/map_nodes',
                {'name': '测试节点', 'region': '华东', 'nodeTypeId': node_type_id,
                 'x': 1.5, 'y': 2.5}, admin, raw=True)
    body = resp.json()
    check('地图节点新增（行字段照旧口径）', resp.status_code == 201
          and body.get('region') == '华东' and body.get('nodeTypeId') == node_type_id
          and body.get('x') == 1.5 and body.get('y') == 2.5, str(body)[:200])
    rows = client.get(f'/api/competitions/{cid}/basedata/map_nodes?page=1&pageSize=500',
                      **admin).json()
    node_row = next((r for r in rows.get('items', []) if r.get('name') == '测试节点'), None)
    check('地图节点列表（{id,name,region,x,y} 供原料产地编辑）',
          node_row is not None and all(k in node_row for k in ('id', 'name', 'region', 'x', 'y')),
          str(node_row)[:200])
    resp = post(client,
                f'/api/competitions/{cid}/data-model/types/{fuel_type.get("id")}/records',
                {'name': 'x', 'data': {'price_per_liter': 1}}, p1, raw=True)
    check('动态数据写入仅超管', resp.status_code == 403, str(resp.status_code))

    # ====== 股票管理（股票与资金账户维护） ======
    print('\n== 股票管理（股票与账户维护） ==')
    resp = post(client, f'/api/competitions/{cid}/stock/stocks',
                {'code': 'S-TEST', 'name': '测试股票', 'totalShares': 10000,
                 'initNetProfit': 5000, 'initPrice': 10, 'industryPe': 12.5}, admin, raw=True)
    check('新增股票', resp.status_code == 201 and resp.json().get('currentPrice') == 10,
          str(resp.status_code))
    resp = client.patch(f'/api/competitions/{cid}/stock/stocks/S-TEST',
                        data=json.dumps({'currentPrice': 11.5}),
                        content_type='application/json', **admin)
    check('编辑股票', resp.status_code == 200 and resp.json().get('currentPrice') == 11.5,
          str(resp.status_code))
    p3_id = client.get('/api/me', **p3).json()['id']
    resp = post(client, f'/api/competitions/{cid}/stock/accounts',
                {'name': '测试账户', 'ownerType': 'USER', 'userId': p3_id,
                 'cashBalance': 50000}, admin, raw=True)
    check('新增资金账户', resp.status_code == 201, str(resp.status_code))
    account_id = resp.json().get('id')
    resp = client.delete(f'/api/competitions/{cid}/stock/accounts/{account_id}', **admin)
    check('删除资金账户', resp.status_code == 200, str(resp.status_code))
    resp = client.delete(f'/api/competitions/{cid}/stock/stocks/S-TEST', **admin)
    check('删除股票（无持仓/挂单）', resp.status_code == 200, str(resp.status_code))
    resp = post(client, f'/api/competitions/{cid}/stock/stocks',
                {'code': 'S2', 'name': 'x'}, p1, raw=True)
    check('股票管理写入仅超管', resp.status_code == 403, str(resp.status_code))

    # ================================================== M6：站内信 / 权限
    print('\n== M6 站内信与权限 ==')
    p3_id = client.get('/api/me', **p3).json()['id']
    inbox = client.get('/api/messages', **p1).json()
    check('站内信收件箱（系统通知统一收件箱）', inbox.get('total', 0) > 0, f"{inbox.get('total')} 条")

    resp = post(client, '/api/messages/send',
                {'title': '个人消息', 'body': 'hello', 'recipientUserIds': [p3_id]}, p1, raw=True)
    check('个人站内信自由发送', resp.status_code == 201, str(resp.status_code))
    inbox3 = client.get('/api/messages', **p3).json()
    check('收件人收到站内信', any(i.get('title') == '个人消息' for i in inbox3.get('items', [])),
          str(inbox3.get('total')))

    resp = post(client, '/api/messages/send',
                {'title': '公告', 'body': 'bulk', 'competitionIds': [cid]}, p1, raw=True)
    check('按比赛批量（公告）仅超管', resp.status_code == 403, str(resp.status_code))
    resp = post(client, '/api/messages/send',
                {'title': '公告', 'body': 'bulk', 'competitionIds': [cid]}, admin, raw=True)
    check('超管按比赛批量发送成功', resp.status_code == 201, str(resp.status_code))

    resp = client.get('/api/logs/network', **p1)
    check('网络日志仅系统超管（§15.2）', resp.status_code == 403, str(resp.status_code))
    resp = client.get(f'/api/competitions/{cid}/logs/fields', **p2)
    check('字段日志按公司可见性过滤', resp.status_code == 200, str(resp.status_code))
    resp = client.get('/api/competitions/99999/stock/sync?limit=10', **p1)
    check('不存在的比赛返回干净 404（旧页面残留防 500）', resp.status_code == 404
          and resp.json().get('code') == 404, str(resp.status_code))
    resp = client.get('/api/nonexistent-path-xyz', **p1)
    check('API 错误页为中文 JSON（非 HTML 调试页）',
          resp.status_code == 404 and resp.get('Content-Type', '').startswith('application/json')
          and bool(resp.json().get('message')), resp.get('Content-Type', ''))

    failed = [n for n, ok in results if not ok]
    print(f'\n== 结果：{len(results) - len(failed)}/{len(results)} 通过 ==')
    if failed:
        print('失败项：' + '；'.join(failed))
        sys.exit(1)


if __name__ == '__main__':
    main()
