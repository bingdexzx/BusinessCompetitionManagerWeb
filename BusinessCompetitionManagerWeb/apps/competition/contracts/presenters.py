"""合同展示组装（合同序列化 / 确认时间线 / 检查依据）；纯组装，含审计可见范围过滤。"""

from django.conf import settings


from apps.common import context as ctx
from .freeze import is_overdue
from apps.common.authority import audit_company_ids
from apps.common.labels import op_label
from apps.competition.contracts.models import Contract, ContractModRequest
from apps.competition.fieldlogs.models import FieldLog


def _company_map_for(contracts) -> dict:
    """批量解析合同涉及的公司（消 N+1）。"""
    from apps.competition.companies.models import Company

    ids = set()
    for c in contracts:
        for p in (c.parties or []):
            if p.get('companyId'):
                ids.add(p['companyId'])
    if not ids:
        return {}
    return {co.id: co for co in Company.objects.filter(pk__in=ids)}


def _party_data(contract: Contract, company_map=None) -> list:
    from apps.competition.companies.models import Company
    out = []
    for p in sorted(contract.parties, key=lambda x: x.get('confirmOrder', 0)):
        company = (company_map or {}).get(p.get('companyId'))
        if company is None and company_map is None:
            company = Company.objects.filter(pk=p.get('companyId')).first()
        out.append({
            'role': p['role'],
            'companyId': p.get('companyId'),
            'companyName': company.name if company else p.get('companyName', ''),
            'confirmOrder': p.get('confirmOrder', 0),
            'confirmAt': p.get('confirmAt'),
            'confirmedBy': p.get('confirmedBy'),
            # 拒绝确认（退回草稿）留痕：谁在什么时候因为什么拒绝了
            'rejectedAt': p.get('rejectedAt'),
            'rejectedBy': p.get('rejectedBy'),
            'rejectReason': p.get('rejectReason', ''),
        })
    return out


# 详情页最多返回的流水条数（200+ 轮修改的合同否则会返回上千条）
TIMELINE_MAX = settings.CONTRACT_TIMELINE_MAX
CHECKS_MAX = settings.CONTRACT_CHECKS_MAX


def _cap_latest(items: list, limit: int) -> tuple:
    """只保留最近 limit 条，返回 (截断后的列表, 是否被截断)。"""
    if limit <= 0 or len(items) <= limit:
        return items, False
    return items[-limit:], True


def _contract_data(contract: Contract, *, with_timeline=False, thin=False,
                   company_map=None, viewer=None) -> dict:
    """合同序列化；列表/增量走 thin=True（裁剪 inputs 等大字段）。

    ``with_timeline`` 受审计可见范围约束：参赛代表不可见；管理员按所辖公司；系统超级管理员看全部。
    """
    data = {
        'id': contract.id,
        'contractTypeKey': contract.contract_type_key,
        'pluginVersion': contract.plugin_version,
        'name': contract.name,
        'status': contract.status,
        'statusLabel': contract.get_status_display(),
        'pendingPartyIndex': contract.pending_party_index,
        'parties': _party_data(contract, company_map),
        'unifiedNumber': contract.unified_number,
        'numberedAt': contract.numbered_at.isoformat() if contract.numbered_at else None,
        'executedAt': contract.executed_at.isoformat() if contract.executed_at else None,
        'postedAt': contract.posted_at.isoformat() if contract.posted_at else None,
        'roundNo': contract.round_no,
        'overdue': is_overdue(contract),
        'isBackfill': contract.is_backfill,
        'fiscalYearId': contract.fiscal_year_id,
        'fiscalYear': contract.fiscal_year.year if contract.fiscal_year_id else None,
        'fiscalYearClosed': bool(contract.fiscal_year_id and contract.fiscal_year.status == 'CLOSED'),
        'createdBy': contract.created_by,
        'createdAt': contract.created_at.isoformat(),
        'cancelledAt': contract.cancelled_at.isoformat() if contract.cancelled_at else None,
        'cancelledBy': contract.cancelled_by_username,
        'cancelReason': contract.cancel_reason,
    }
    if not thin or with_timeline:
        data['inputs'] = contract.inputs
    if not thin:
        from .permissions import available_actions
        data['actionVersion'] = contract.action_version
        pending = _pending_modification(contract)
        data['availableActions'] = available_actions(contract, viewer, pending)
        if pending is not None:
            scope = audit_company_ids(viewer, ctx.get_competition_id())
            participants = list(contract.parties or [])
            if contract.status == Contract.Status.MOD_SIGNING:
                participants.extend(pending.get('proposedParties') or [])
            if '*' in scope or any(p.get('companyId') in scope for p in participants):
                data['pendingModification'] = pending
    if with_timeline and contract.plugin_version:
        from .services import contract_module_for
        try:
            module = contract_module_for(contract.contract_type_key, contract.plugin_version)
            data['lockedSchema'] = dict(partyRoles=module.PARTY_ROLES, inputSchema=module.INPUT_SCHEMA)
        except (ValueError, OSError, AttributeError):
            # 插件失效时保留历史详情，不用其他版本代替。
            data['lockedSchema'] = None
    if with_timeline and viewer and viewer.is_superuser:
        data['versions'] = [
            {'roundNo': v.round_no, 'name': v.name, 'pluginVersion': v.plugin_version,
             'inputs': v.inputs, 'parties': v.parties, 'postedAt': v.posted_at}
            for v in contract.versions.all()]
    if with_timeline:
        scope = audit_company_ids(viewer, ctx.get_competition_id())
        if scope:
            scoped = None if '*' in scope else scope
            party_ids = {int(p['companyId']) for p in (contract.parties or [])
                         if p.get('companyId')}
            # 审计范围：'*' = 全部；空集 = 无审计可见性（参赛代表）
            if scoped is None or (scoped & party_ids):
                timeline, timeline_truncated = _cap_latest(
                    _timeline(contract, company_ids=scoped), TIMELINE_MAX)
                checks = _checks_data(contract, company_ids=scoped)
                checks_truncated = 0 < CHECKS_MAX < len(checks)
                if checks_truncated:
                    checks = checks[:CHECKS_MAX]
                data['timeline'] = timeline
                if contract.status == Contract.Status.EXEC_FAILED:
                    failures = [n for n in timeline if n['type'] in ('CONTRACT_EXEC_FAILED', 'CONTRACT_RETRY_FAILED')]
                    data['executionFailure'] = failures[-1] if failures else None
                data['timelineTruncated'] = timeline_truncated
                data['checks'] = checks
                data['checksTruncated'] = checks_truncated
    return data


def _pending_modification(contract: Contract) -> dict | None:
    """当前进行中的修改流程（供详情页展示申请理由与待审核的最终修改内容）。"""
    mod = contract.mod_requests.filter(
        status__in=[
            ContractModRequest.Status.APPLYING,
            ContractModRequest.Status.EDITING,
            ContractModRequest.Status.SUBMITTED,
            ContractModRequest.Status.SIGNING,
        ],
    ).order_by('-created_at').first()
    if mod is None:
        return None
    return {
        'id': mod.id,
        'isTermination': mod.is_termination,
        'requestedBy': mod.requested_by,
        'status': mod.status,
        'statusLabel': mod.get_status_display(),
        'reason': mod.reason,
        'requestedByUsername': mod.requested_by_username,
        'createdAt': mod.created_at.isoformat(),
        'reviewedBy': mod.reviewed_by,
        'reviewedAt': mod.reviewed_at.isoformat() if mod.reviewed_at else None,
        'reviewNote': mod.review_note,
        'proposedInputs': mod.proposed_inputs,
        'proposedParties': mod.proposed_parties,
        'submittedAt': mod.submitted_at.isoformat() if mod.submitted_at else None,
        'submittedByUsername': mod.submitted_by_username,
        'contentReviewedBy': mod.content_reviewed_by,
        'contentReviewedByUsername': mod.content_reviewed_by_username,
        'contentReviewedAt': (
            mod.content_reviewed_at.isoformat() if mod.content_reviewed_at else None),
        'contentReviewNote': mod.content_review_note,
    }


def _checks_data(contract: Contract, company_ids=None) -> list:
    """检查记录：含依据快照与重演值（replayBasis，上游修改后按账本链重算）。

    ``company_ids`` 非空时只保留这些公司角色对应的依据。
    """
    from apps.competition.contracts import ledger

    return ledger.annotate_checks(contract, company_ids=company_ids)


def _timeline(contract: Contract, company_ids=None) -> list:
    """确认时间线：谁在什么时候确认 + 设备信息 + 全流程节点。

    文案一律中文：角色取插件 ``PARTY_ROLES[].label``，字段取 ``IndustryField.name``，操作人显示用户名。
    ``company_ids`` 非空时，字段变更节点只保留这些公司的流水。
    """
    from django.contrib.auth import get_user_model

    from apps.common.devices import localize_snapshot
    from apps.competition.contracts import services as contract_services
    from apps.competition.industries.models import IndustryField

    # 参与方角色 → 中文名；插件缺失时退回角色键，不影响时间线
    role_labels: dict[str, str] = {}
    try:
        module = contract_services.contract_module_for(
            contract.contract_type_key, contract.plugin_version)
        for role in getattr(module, 'PARTY_ROLES', None) or []:
            key = role.get('role')
            if key:
                role_labels[key] = role.get('label') or key
    except Exception:
        role_labels = {}

    value_logs = list(FieldLog.objects.filter(
        contract=contract, event=FieldLog.Event.VALUE_CHANGE,
        **({'company_id__in': company_ids} if company_ids is not None else {}))[:200])
    from apps.competition.companies.models import Company
    from apps.competition.industries.services import company_industry_field_map

    all_fields = list(IndustryField.objects.filter(
        field_key__in={log.field_key for log in value_logs}))
    companies_by_id = Company.objects.in_bulk(
        {log.company_id for log in value_logs if log.company_id is not None})
    field_names = {}
    for log in value_logs:
        cache_key = (log.company_id, log.field_key)
        if cache_key in field_names:
            continue
        company = companies_by_id.get(log.company_id)
        definition = (
            company_industry_field_map(company, all_fields).get(log.field_key)
            if company is not None else None
        )
        if definition is None:
            definition = next(
                (f for f in all_fields if f.field_key == log.field_key), None)
        field_names[cache_key] = (
            definition.name or definition.field_key
            if definition is not None else log.field_key
        )

    mod_requests = list(contract.mod_requests.all())
    user_ids = {contract.created_by}
    for m in mod_requests:
        user_ids.update(
            uid for uid in (m.reviewed_by, m.submitted_by, m.content_reviewed_by) if uid)
    user_ids.discard(None)
    usernames = dict(
        get_user_model().objects.filter(pk__in=user_ids).values_list('id', 'username'))

    def user_label(user_id) -> str:
        if not user_id:
            return '系统'
        return usernames.get(user_id) or f'用户#{user_id}'

    nodes = [{
        'type': 'CREATED', 'at': contract.created_at.isoformat(),
        'title': '合同创建', 'actor': user_label(contract.created_by), 'detail': '',
    }]
    from apps.competition.audit.models import AuditLog
    titles = {
        'CONTRACT_SUBMIT': '提交签署', 'CONTRACT_REJECT': '拒绝签署',
        'CONTRACT_EXEC_FAILED': '自动执行失败', 'CONTRACT_RETRY_FAILED': '重试失败',
        'CONTRACT_RETURN_DRAFT': '退回修改，原签署已失效',
        'CONTRACT_RETRY_EXECUTE': '重试执行成功', 'CONTRACT_BACKFILL_REVIEW': '补录审核',
        'CONTRACT_DRAFT_UPDATE': '修改草稿', 'CONTRACT_WITHDRAW': '撤销申请',
    }
    events = AuditLog.objects.filter(target=str(contract.pk), action__in=titles).order_by('-pk')[:TIMELINE_MAX]
    for event in events:
        detail = event.payload.get('reason', '')
        if event.action == 'CONTRACT_BACKFILL_REVIEW':
            detail = ('通过' if event.payload.get('approve') else '驳回')
            if event.payload.get('note'):
                detail += ' · ' + str(event.payload['note'])
        nodes.append({'type': event.action, 'at': event.occurred_at.isoformat(),
                      'title': titles[event.action], 'actor': event.actor_username,
                      'detail': detail, 'traceId': event.trace_id})
    if contract.cancelled_at and not (contract.is_backfill and not contract.posted_at and contract.cancel_reason.startswith('补录驳回')):
        nodes.append({'type': 'TERMINATED', 'at': contract.cancelled_at.isoformat(),
                      'title': '合同终止', 'actor': contract.cancelled_by_username,
                      'detail': contract.cancel_reason})
    for c in contract.confirmations.all():
        snapshot = localize_snapshot(c.device_snapshot)
        nodes.append({
            'type': 'CONFIRM', 'at': c.confirmed_at.isoformat(),
            'title': (f'修改申请 #{c.modification_id} 重新签署 · ' if c.modification_id else '')
                     + f'参与方 {role_labels.get(c.party_role, c.party_role)} 确认',
            'actor': c.confirmed_by_username or user_label(c.confirmed_by),
            'detail': (f'IP {c.ip or "-"} / 设备 {snapshot.get("browser") or "未知"}'
                       if company_ids is None or c.company_id in company_ids else ''),
            'traceId': c.trace_id,
        })
    if contract.numbered_at:
        nodes.append({
            'type': 'NUMBERED', 'at': contract.numbered_at.isoformat(),
            'title': f'生成统一编号 {contract.unified_number}', 'actor': '系统', 'detail': '',
        })
    if contract.executed_at:
        nodes.append({
            'type': 'EXECUTED', 'at': contract.executed_at.isoformat(),
            'title': '自动执行', 'actor': '系统', 'detail': '执行插件逻辑，产生字段效果',
        })
    for version in contract.versions.exclude(round_no=contract.round_no).filter(posted_at__isnull=False):
        nodes.append({'type': 'POSTED', 'at': version.posted_at.isoformat(),
                      'title': f'第 {version.round_no + 1} 版生效', 'actor': '系统', 'detail': '历史版本'})
    if contract.posted_at:
        nodes.append({
            'type': 'POSTED', 'at': contract.posted_at.isoformat(),
            'title': f'落账（第 {contract.round_no + 1} 版）', 'actor': '系统',
            'detail': '再次运行检查通过，合同落账生效',
        })
    decisions = AuditLog.objects.filter(target=str(contract.pk), action='CONTRACT_CONTENT_DECISION')
    reviewed = set()
    for event in decisions:
        reviewed.add(event.payload.get('requestId'))
        nodes.append({'type': 'MOD_CONTENT_REVIEW', 'at': event.occurred_at.isoformat(),
                      'title': '超级管理员审核修改内容：' + ('通过' if event.payload.get('approve') else '驳回'),
                      'actor': event.actor_username, 'detail': event.payload.get('note', '')})
    for mod in mod_requests:
        purpose = '终止' if mod.is_termination else '修改'
        if mod.status == ContractModRequest.Status.CANCELLED:
            nodes.append({
                'type': 'REQUEST_CANCELLED', 'at': mod.updated_at.isoformat(),
                'title': f'{purpose}申请已取消', 'actor': '', 'detail': mod.content_review_note or mod.review_note,
            })
        nodes.append({
            'type': 'TERM_APPLY' if mod.is_termination else 'MOD_APPLY', 'at': mod.created_at.isoformat(),
            'title': f'申请{purpose}（{mod.requested_by_username}）',
            'actor': mod.requested_by_username, 'detail': f'理由：{mod.reason}',
        })
        if mod.reviewed_by:
            nodes.append({
                'type': 'TERM_REVIEW' if mod.is_termination else 'MOD_REVIEW',
                'at': (mod.reviewed_at or mod.updated_at).isoformat(),
                'title': f'超级管理员审核{purpose}申请：'
                + ('驳回' if mod.status == ContractModRequest.Status.REJECTED else '通过'),
                'actor': user_label(mod.reviewed_by), 'detail': mod.review_note,
            })
        if mod.submitted_at:
            nodes.append({
                'type': 'MOD_SUBMIT', 'at': mod.submitted_at.isoformat(),
                'title': '提交最终修改内容',
                'actor': mod.submitted_by_username or user_label(mod.submitted_by),
                'detail': '等待超级管理员审核',
            })
        if mod.content_reviewed_at and mod.pk not in reviewed:
            nodes.append({
                'type': 'MOD_CONTENT_REVIEW', 'at': mod.content_reviewed_at.isoformat(),
                'title': '超级管理员审核修改内容：'
                + ('驳回' if mod.status == ContractModRequest.Status.EDITING else '通过'),
                'actor': user_label(mod.content_reviewed_by),
                'detail': mod.content_review_note,
            })
    for log in value_logs:
        nodes.append({
            'type': 'FIELD', 'at': log.occurred_at.isoformat(),
            'title': f'字段 {field_names.get((log.company_id, log.field_key), log.field_key)} {op_label(log.op)}',
            'actor': log.operator_username,
            'detail': f'{log.before_raw} → {log.after_raw}（{log.get_source_display()}）',
            'traceId': log.trace_id,
        })
    from datetime import datetime
    nodes.sort(key=lambda n: datetime.fromisoformat(n['at']).timestamp())
    return nodes
