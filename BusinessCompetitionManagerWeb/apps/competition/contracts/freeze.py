"""合同冻结与超时提醒。冻结只在流程明确结束后解除。"""

from django.conf import settings
from django.utils import timezone
from .errors import ContractError
from .models import Contract, ContractModRequest
from apps.competition.ledger.models import ContractFreeze

ALL_FIELDS = '*'  # ContractFreeze.field_key 哨兵：整公司全部资源

# 审批超时：修改申请/补录审核超过该小时数仍未处理即催办
OVERDUE_HOURS = settings.CONTRACT_OVERDUE_HOURS

OVERDUE_STATUSES = ('MOD_APPLYING', 'MOD_EDITING', 'MOD_REVIEWING', 'MOD_SIGNING', 'TERM_REVIEW', 'BACKFILL_REVIEW')

def is_overdue(contract: Contract, *, now=None) -> bool:
    """待审批单据是否已超过 OVERDUE_HOURS 未处理。"""
    from datetime import timedelta

    if contract.status not in OVERDUE_STATUSES:
        return False
    now = now or timezone.now()
    return contract.updated_at <= now - timedelta(hours=OVERDUE_HOURS)

def notify_overdue(contract: Contract, *, now=None) -> int:
    """给超管与申请方发超时催办；同一单据只催一次（记 overdue_notified_at）。"""
    from apps.competition.messages.services import send_message

    if not is_overdue(contract, now=now):
        return 0
    if contract.overdue_notified_at is not None:
        return 0

    label = contract.unified_number or contract.name or f'合同 #{contract.id}'
    kind_label = contract.get_status_display()
    hours = OVERDUE_HOURS

    # 催办超管
    from apps.common.authority import competition_super_admin_ids

    sent = 0
    for uid in competition_super_admin_ids() or []:
        send_message(
            uid, kind='CONTRACT_OVERDUE',
            title=f'合同 {label} 的{kind_label}已超过 {hours} 小时未处理',
            body='请尽快审批；未处理的冻结可能阻塞参与方操作和财年切换。',
            payload={'contractId': contract.id, 'status': contract.status},
        )
        sent += 1

    # 重签时也通知正在等待的签署方。
    applicant_id = None
    mod = contract.mod_requests.filter(status__in=['APPLYING', 'SUBMITTED', 'EDITING', 'SIGNING']).first()
    if mod is not None:
        applicant_id = mod.submitted_by if contract.status == 'MOD_REVIEWING' else mod.requested_by
        applicant_id = applicant_id or mod.requested_by
    applicant_id = applicant_id or contract.created_by
    if mod and contract.status == 'MOD_SIGNING':
        from .permissions import signing_managers
        parties = mod.proposed_parties or []
        if contract.pending_party_index < len(parties):
            for uid in set(signing_managers(parties[contract.pending_party_index]['companyId'])) - {applicant_id}:
                send_message(uid, kind='CONTRACT_SIGN_WAIT', title=f'合同 {label} 等待重新签署',
                             body='请核对新版内容后签署或拒签。', payload={'contractId': contract.pk})
                sent += 1
    if applicant_id:
        send_message(
            applicant_id, kind='CONTRACT_OVERDUE_WAIT',
            title=f'合同 {label} 的{kind_label}仍在审核中',
            body=f'已超过 {hours} 小时未处理，已提醒超级管理员，请耐心等待。',
            payload={'contractId': contract.id},
        )
        sent += 1

    contract.overdue_notified_at = timezone.now()
    # 只写催办时间：不要动 updated_at，否则单据会看起来「刚更新过」，超时判断与排序都会被带偏
    contract.save(update_fields=['overdue_notified_at'])
    return sent

def assert_available(contract, resources):
    """同公司仅互斥重叠字段。无法推断范围的合同仍与该公司所有字段互斥。"""
    for company_id, keys in resources.items():
        blocked = ContractFreeze.objects.filter(company_id=company_id, unfrozen_at=None).exclude(contract=contract)
        if ALL_FIELDS not in keys:
            blocked = blocked.filter(field_key__in=keys | {ALL_FIELDS})
        if blocked.exists():
            raise ContractError('其他合同正在修改或等待终止，相关资源已冻结')


def assert_region_writable(region_id, field_key, contract=None):
    from django.db.models import F
    from .models import ContractFieldEffect

    blocked = ContractFieldEffect.objects.filter(
        region_id=region_id, field_key=field_key, round_no=F('contract__round_no'),
        contract__freezes__isnull=False, contract__freezes__unfrozen_at=None)
    if contract:
        blocked = blocked.exclude(contract=contract)
    if blocked.exists():
        raise ContractError('区域字段已有合同正在修改或等待终止，请先完成审批')


def freeze_contract(contract, *, proposed=None):
    from collections import defaultdict
    resources = defaultdict(set)
    for company_id, field, region in contract.effects.filter(round_no=contract.round_no).values_list(
            'company_id', 'field_key', 'region_id'):
        if region:
            assert_region_writable(region, field, contract)
        resources[company_id].add(ALL_FIELDS if region else field)
    # 没有效果明细时保守地冻结全部参与方，新参与方没有历史效果也按整公司保护。
    if not resources:
        for p in contract.parties:
            if p.get('companyId'):
                resources[p['companyId']].add(ALL_FIELDS)
    for p in proposed or []:
        if p['companyId'] not in resources:
            resources[p['companyId']].add(ALL_FIELDS)
    assert_available(contract, resources)
    for cid, keys in resources.items():
        for key in keys:
            ContractFreeze.objects.get_or_create(
                contract=contract, company_id=cid, field_key=key, unfrozen_at__isnull=True,
                defaults={'reason': f'合同 {contract.unified_number or contract.pk} 审批或签署中'})


def unfreeze_contract(contract: Contract, reason: str = ''):
    now = timezone.now()
    contract.freezes.filter(unfrozen_at__isnull=True).update(unfrozen_at=now, reason=reason[:200])

def assert_field_writable(company_id, field_key):
    """手工/非合同写入路径守卫：检查指定字段是否被冻结。

    只要存在未解除的冻结行（``field_key='*'`` 或该字段本身）就说明修改流程进行中。
    """
    freeze = (
        ContractFreeze.objects
        .filter(company_id=company_id, field_key__in=[field_key, ALL_FIELDS],
                unfrozen_at__isnull=True)
        .select_related('contract')
        .first()
    )
    if freeze is not None:
        label = freeze.contract.unified_number or freeze.contract.id
        raise ContractError(
            f'公司有合同正在修改（合同 {label}），资源已冻结，暂不能修改字段 {field_key}'
        )

def _assert_no_active_modification(contract: Contract):
    """其他合同执行守卫：参与方公司有进行中的合同修改时，该合同不能落账。"""
    company_ids = {p.get('companyId') for p in contract.parties if p.get('companyId')}
    if not company_ids:
        return
    blocker = (
        ContractFreeze.objects
        .filter(company_id__in=company_ids, field_key=ALL_FIELDS, unfrozen_at__isnull=True)
        .exclude(contract=contract)
        .select_related('contract')
        .first()
    )
    if blocker is not None:
        label = blocker.contract.unified_number or blocker.contract.id
        raise ContractError(
            f'参与方公司有合同正在修改（合同 {label}），资源冻结中，暂不能执行该合同'
        )
