"""账本重演：按实际值行重放当前生效轮次的效果，得到各节点的重演值。

不可变审计（ContractFieldEffect.before/after）保留落账当时的事实；上游修改重落后，
下游节点重演值自动重算。链顺序按字段变更记录主键，参与链的效果 = 当前轮次，
不含软删/已取消合同及区域字段效果。检查依据（ContractCheck.basis）展示时按链上重算值
替换（replayBasis）。
"""

from apps.competition.contracts.models import Contract, ContractFieldEffect
from plugins_runtime import ops


def _assemble_chain(company_id, field_key, rows, real_value, changes, *, origin=None) -> dict:
    """由已取好的效果行/真实值/非合同变更装配一条链（纯内存，无 SQL）。"""
    if not rows:
        return {
            'companyId': company_id, 'fieldKey': field_key,
            'initialValue': None, 'currentValue': real_value,
            'replayValue': real_value, 'drift': 0, 'nodes': [],
            'nonContractChanges': changes,
        }
    initial = (origin or rows[0]).before_raw
    cur = initial
    nodes = []
    for effect in rows:
        before = cur
        after = ops.apply(before, effect.op, effect.value_raw)
        contract = effect.contract
        nodes.append({
            'effectId': effect.id,
            'contractId': contract.id,
            'contractName': contract.name or f'合同 #{contract.id}',
            'unifiedNumber': contract.unified_number,
            'roundNo': effect.round_no,
            'op': effect.op,
            'value': effect.value_raw,
            'auditBefore': effect.before_raw,
            'auditAfter': effect.after_raw,
            'replayBefore': before,
            'replayAfter': after,
        })
        cur = after
    try:
        drift = float(real_value) - float(cur) if real_value is not None else None
    except (TypeError, ValueError):
        drift = None
    return {
        'companyId': company_id, 'fieldKey': field_key,
        'initialValue': initial,
        'currentValue': real_value,
        'replayValue': cur,
        'drift': drift,
        'nodes': nodes,
        'nonContractChanges': changes,
    }


def _serialize_change(row) -> dict:
    return {
        'id': row.id,
        'source': row.source,
        'sourceLabel': row.get_source_display(),
        'op': row.op,
        'before': row.before_raw,
        'after': row.after_raw,
        'operator': row.operator_username or '系统',
        'occurredAt': row.occurred_at.isoformat(),
    }


def field_chains(pairs, *, fiscal_year_id=None) -> dict:
    """批量建链：一次取效果、一次取真实值、一次取非合同变更（消 N+1）。

    ``pairs`` = {(company_id, field_key)}；返回同 key 的链字典。
    """
    pairs = {(int(c), str(f)) for c, f in pairs if c and f}
    if not pairs:
        return {}
    from django.db.models import Q

    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.industries.models import CompanyFieldValue

    company_ids = {c for c, _f in pairs}
    field_keys = {f for _c, f in pairs}

    # 1) 生效效果链：一条 SQL 取全部
    rows = (ContractFieldEffect.objects
            .filter(contract__deleted_at__isnull=True,
                    region__isnull=True,
                    company_id__in=company_ids, field_key__in=field_keys)
            .select_related('contract')
            .order_by('created_at', 'id'))
    grouped = {}
    origins = {}
    for effect in rows:
        spec = effect.definition_snapshot or {}
        if (effect.contract.is_backfill and spec.get('data_table') == 'ENTITY'
                and spec.get('timer_enabled')):
            continue  # 仅影响历史额度，不能参与当前实体余额重演。
        # 旧比赛没有 FieldChange。基准必须早于被替换的轮次，不能从首笔仍生效的中间余额起算。
        for period in {None, effect.contract.fiscal_year_id}:
            origins.setdefault((effect.company_id, effect.field_key, period), effect)
        if effect.contract.status == Contract.Status.CANCELLED or effect.round_no != effect.contract.round_no:
            continue   # 已回滚轮次不进链
        grouped.setdefault((effect.company_id, effect.field_key), []).append(effect)

    # 2) 真实值：实体行优先，其次最新财年
    real = {}
    for row in (CompanyFieldValue.objects
                .filter(company_id__in=company_ids, field_key__in=field_keys)
                .select_related('fiscal_year').order_by('field_key', 'company_id')):
        key = (row.company_id, row.field_key)
        current = real.get(key)
        if current and fiscal_year_id and current.fiscal_year_id == fiscal_year_id:
            continue
        if (current is None or (fiscal_year_id and row.fiscal_year_id == fiscal_year_id)
                or (row.fiscal_year_id and (not current.fiscal_year_id
                    or row.fiscal_year.year > current.fiscal_year.year))):
            real[key] = row

    def real_value(key):
        row = real.get(key)
        return None if row is None else row.value

    # 3) 非合同变更：一次取最近若干条，按 pair 分组截 20 条
    limit = max(200, 20 * len(pairs))
    changes = {}
    logs = (FieldLog.objects
            .filter(company_id__in=company_ids, field_key__in=field_keys,
                    event=FieldLog.Event.VALUE_CHANGE)
            .filter(Q(contract__isnull=True)
                    | Q(source=FieldLog.Source.BACKFILL_SYNC))
            .order_by('-occurred_at')[:limit])
    for log in logs:
        bucket = changes.setdefault((log.company_id, log.field_key), [])
        if len(bucket) < 20:
            bucket.append(_serialize_change(log))

    from apps.competition.fieldlogs.models import FieldChange
    from apps.competition.fieldlogs.services import active_changes, complete_history, legacy_change, opening_value
    histories = {}
    for change in FieldChange.objects.filter(
            target=FieldChange.Target.COMPANY, company_id__in=company_ids,
            field_key__in=field_keys).order_by('pk'):
        key = (change.company_id, change.field_key)
        if key in real and change.fiscal_year_id == real[key].fiscal_year_id:
            histories.setdefault(key, []).append(change)

    result = {}
    for key in pairs:
        history = histories.get(key, [])
        fy = real[key].fiscal_year_id if key in real else None
        effects = [e for e in grouped.get(key, [])
                   if not fy or e.contract.fiscal_year_id == fy]
        chain = _assemble_chain(*key, effects, real_value(key), changes.get(key, []),
                                origin=origins.get((*key, fy)))
        chain['fiscalYearId'] = fy
        # 无变更链的旧合同保留旧展示；完整链包含人工、定时器及其他独立写入。
        tracked = {r.effect_id for r in history if r.role == FieldChange.Role.EFFECT}
        if history and (tracked or any(r.role == FieldChange.Role.BACKFILL_SYNC for r in history)):
            nodes = {n['effectId']: n for n in chain['nodes']}
            legacy = [legacy_change(e, real[key].fiscal_year) for e in effects
                      if e.pk not in tracked and not e.contract.is_backfill]
            history = complete_history(history, legacy)
            cur = chain['initialValue'] = opening_value(history)
            for r in active_changes(history):
                before = cur
                cur = ops.apply(cur, r.op, r.value_raw)
                if r.effect_id in nodes:
                    nodes[r.effect_id].update(replayBefore=before, replayAfter=cur)
            chain['replayValue'] = cur
            try:
                chain['drift'] = float(real_value(key)) - float(cur)
            except (ValueError, TypeError):
                chain['drift'] = None
        result[key] = chain
    return result


def field_chain(company_id, field_key) -> dict:
    """单条链（内部走批量实现）。"""
    return field_chains({(company_id, field_key)})[(int(company_id), str(field_key))]


def _active_effects(contract: Contract):
    if contract.deleted_at or contract.status == Contract.Status.CANCELLED:
        return []
    return list(contract.effects.filter(round_no=contract.round_no)
                .order_by('created_at', 'id'))


def annotate_effects(contract: Contract) -> list:
    """合同效果 + 重演前后值（replayBefore/replayAfter）；已回滚轮次不参与。

    区域字段效果（``region_id`` 非空）不参与公司字段链重演（链是按公司字段建的），
    只回显审计前后值；``target`` 区分 COMPANY / REGION。
    """
    pairs = {(e.company_id, e.field_key) for e in _active_effects(contract) if not e.region_id}
    chains = field_chains(pairs, fiscal_year_id=contract.fiscal_year_id)
    out = []
    for e in contract.effects.select_related('region').order_by('-round_no', 'created_at', 'id'):
        active = (
            e.round_no == contract.round_no
            and not contract.deleted_at
            and contract.status != Contract.Status.CANCELLED
        )
        node = None
        if active and not e.region_id:
            for n in chains[(e.company_id, e.field_key)]['nodes']:
                if n['effectId'] == e.id:
                    node = n
                    break
        out.append({
            'id': e.id, 'companyId': e.company_id, 'fieldKey': e.field_key,
            'target': 'REGION' if e.region_id else 'COMPANY',
            'regionId': e.region_id,
            'regionName': e.region.name if e.region_id else '',
            'op': e.op, 'value': e.value_raw,
            'before': e.before_raw, 'after': e.after_raw,
            'roundNo': e.round_no, 'createdAt': e.created_at.isoformat(),
            'roundStatus': 'ACTIVE' if active else 'ROLLED_BACK',
            'isCurrent': active,
            'replayBefore': node['replayBefore'] if node else None,
            'replayAfter': node['replayAfter'] if node else None,
        })
    return out


def annotate_checks(contract: Contract, chains: dict = None, company_ids=None) -> list:
    """检查记录 + 依据重演替换（replayBasis：链上对应节点的重算值）。

    性能：``chains`` 为空时先一次性算出检查依据涉及的 (公司, 字段) 链，避免逐项查库。
    """
    party_companies = {p['role']: p.get('companyId') for p in (contract.parties or [])}
    checks = list(contract.checks.all())
    if chains is None:
        pairs = set()
        for check in checks:
            for role, fields in (check.basis or {}).items():
                company_id = party_companies.get(role)
                if not company_id:
                    continue
                for field in (fields or {}):
                    pairs.add((int(company_id), field))
        chains = field_chains(pairs, fiscal_year_id=contract.fiscal_year_id)

    out = []
    for check in checks:
        mapping = check.role_companies
        basis = {role: values for role, values in (check.basis or {}).items()
                 if company_ids is None or mapping.get(role) in company_ids}
        # 本地序列化（不依赖 views，避免循环依赖）
        active = (
            check.round_no == contract.round_no
            and not contract.deleted_at
            and contract.status != Contract.Status.CANCELLED
        )
        row = {
            'id': check.id,
            'roundNo': check.round_no,
            'checkpoint': check.checkpoint,
            'checkpointLabel': check.get_checkpoint_display(),
            'problems': check.problems,
            'passed': check.passed,
            'checkedBy': check.checked_by_username or (str(check.checked_by) if check.checked_by else '系统'),
            'checkedAt': check.checked_at.isoformat(),
            'roundStatus': 'ACTIVE' if active else 'HISTORY',
            'basis': basis,
        }
        replay_basis = {}
        for role, fields in basis.items():
            company_id = mapping.get(role) if active else None
            for field, value in (fields or {}).items():
                replay_value = value
                if company_id:
                    chain = chains.get((int(company_id), field))
                    if chain:
                        # 该合同在链上的节点位置 → 重演前值（=检查时「应看到」的重算值）
                        for n in chain['nodes']:
                            if n['contractId'] == contract.id:
                                replay_value = n['replayBefore']
                                break
                replay_basis.setdefault(role, {})[field] = replay_value
        row['replayBasis'] = replay_basis
        out.append(row)
    return out


def contract_ledger(contract: Contract, company_ids=None) -> dict:
    """合同资金账本链：该合同触及的每个 (公司, 字段) 的全链（含检查依据重演）。

    区域字段效果不属于公司资金链，不在此展开（在效果审计里展示）。
    """
    pairs = {(e.company_id, e.field_key) for e in _active_effects(contract) if not e.region_id}
    chains = field_chains(pairs, fiscal_year_id=contract.fiscal_year_id)
    return {
        'chains': [chains[pair] for pair in sorted(pairs)],
        'checks': annotate_checks(contract, chains, company_ids),
    }
