"""合同代签仅按比赛管理员的明确辖区授权。"""

from apps.common.authority import user_membership
from apps.common.context import get_competition_id
from apps.global_.memberships.models import CompetitionMembership


def can_represent(user, company_id):
    if user.is_superuser:
        return True
    member = user_membership(user, get_competition_id())
    return bool(member and member.identity == CompetitionMembership.Identity.ADMIN
                and company_id in (member.managed_companies or []))


def signing_managers(company_id):
    members = CompetitionMembership.objects.filter(
        competition_id=get_competition_id(), is_active=True, identity=CompetitionMembership.Identity.ADMIN)
    return {member.user_id for member in members if company_id in (member.managed_companies or [])}


def reversal_block(contract):
    """可用操作和持锁写入共用跨期检查。"""
    from .backfill import _tracked_sync_records
    from .errors import ContractError
    from apps.competition.fiscal.models import FiscalYear

    if contract.is_backfill:
        if contract.backfill_sync_tracked or contract.backfill_syncs.exists():
            try:
                _tracked_sync_records(contract, contract.round_no)
            except ContractError as exc:
                return str(exc)
    elif not contract.fiscal_year_id and contract.posted_at and FiscalYear.objects.exists():
        return '无财年合同已跨期，请先核对结转'
    return ''


def available_actions(contract, viewer, pending=None):
    """合同详情的可用操作。写入时仍由接口和持锁状态机校验。"""
    from apps.common.capabilities import has_capability
    from apps.global_.competitions.models import Competition

    if not viewer or not viewer.is_authenticated or contract.deleted_at or contract.status == 'CANCELLED':
        return []
    cid = get_competition_id()
    if Competition.objects.filter(pk=cid, rules_frozen=True).exists():
        return []
    root = viewer.is_superuser
    membership = None if root else user_membership(viewer, cid)
    if not root and (not membership or membership.identity != CompetitionMembership.Identity.ADMIN):
        return []
    managed = set(membership.managed_companies or []) if membership else set()
    can_write = root or has_capability(viewer, 'act.contracts', cid)
    can_modify = root or has_capability(viewer, 'act.contracts_modify', cid)
    state = contract.status
    original = root or any(p.get('companyId') in managed for p in contract.parties)
    closed = not contract.is_backfill and contract.fiscal_year_id and contract.fiscal_year.status == 'CLOSED'
    actions = []
    if pending and can_write and (root or pending['requestedBy'] == viewer.pk):
        actions.append('withdraw')
    if closed and (contract.posted_at or state == 'POSTED'):
        return actions
    if (state == 'POSTED' or state.startswith('MOD_')) and reversal_block(contract):
        return actions
    if state == 'EXEC_FAILED' and not contract.fiscal_year_id and contract.numbered_at:
        from apps.competition.fiscal.models import FiscalYear
        closed = FiscalYear.objects.exists()
    if state == 'DRAFT' and can_write and original and not closed:
        actions.extend(['editDraft', 'submit'])
    if state in ('PENDING_PARTY', 'MOD_SIGNING') and can_write:
        parties = ((pending or {}).get('proposedParties') or []) if state == 'MOD_SIGNING' else contract.parties
        ordered = sorted(parties, key=lambda p: p.get('confirmOrder', 0))
        index = contract.pending_party_index
        if index < len(ordered) and (root or ordered[index].get('companyId') in managed):
            if not closed:
                actions.append('confirm')
            actions.append('reject')
    if state == 'EXEC_FAILED' and can_write and original and not closed:
        actions.append('retry')
        if not contract.posted_at and not contract.effects.exists():
            actions.append('returnToDraft')
    if original and can_modify:
        if state == 'POSTED':
            actions.append('requestModify')
        if state == 'MOD_EDITING':
            actions.append('submitChanges')
    if root:
        if state.startswith('MOD_'):
            actions.extend(['previewTermination', 'terminate'])
        review = {'MOD_APPLYING': 'reviewModify', 'MOD_REVIEWING': 'reviewContent',
                  'TERM_REVIEW': 'reviewTermination', 'BACKFILL_REVIEW': 'reviewBackfill'}
        if state in review:
            actions.append(review[state])
        if state in ('DRAFT', 'PENDING_PARTY', 'PENDING_EXEC', 'EXEC_FAILED') and not contract.posted_at:
            actions.append('delete')
    if original and can_write and not pending and not state.startswith('MOD_') and state != 'TERM_REVIEW':
        actions.append('requestTermination' if state == 'POSTED' and not root else 'terminate')
    if original and can_write and state in ('POSTED', 'TERM_REVIEW'):
        actions.append('previewTermination')
    return actions
