"""合同冻结与超时：修改流程冻结窗口、字段可写校验、超时自动过期。"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import json
import math
import logging
from apps.common import context as ctx
from apps.competition.contracts.audit import write_field_log
from apps.competition.contracts.errors import (
    CheckFailedError, ContractError, ContractPermissionError,
)
from apps.competition.contracts.models import (
    Contract, ContractConfirmation, ContractFieldEffect, ContractModRequest, NumberSequence,
)
from apps.competition.contracts.region_effects import apply_region_effect
from apps.competition.contracts.values import (
    effect_after, ensure_numeric_effect, resolve_effect_company,
)
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.ledger.models import ContractFreeze
from plugins_runtime import ops

ALL_FIELDS = '*'  # ContractFreeze.field_key 哨兵：整公司全部资源

# 审批超时：修改申请/补录审核超过该小时数仍未处理即催办
OVERDUE_HOURS = settings.CONTRACT_OVERDUE_HOURS

OVERDUE_STATUSES = ('MOD_APPLYING', 'MOD_REVIEWING', 'BACKFILL_REVIEW')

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
    if contract.status == 'MOD_APPLYING':
        kind_label = '修改申请'
    elif contract.status == 'MOD_REVIEWING':
        kind_label = '修改内容审核'
    else:
        kind_label = '补录审核'
    hours = OVERDUE_HOURS

    # 催办超管
    from apps.common.authority import competition_super_admin_ids

    sent = 0
    for uid in competition_super_admin_ids() or []:
        send_message(
            uid, kind='CONTRACT_OVERDUE',
            title=f'合同 {label} 的{kind_label}已超过 {hours} 小时未处理',
            body='请尽快审批；超时不影响系统运行，但会阻塞参与方后续操作。',
            payload={'contractId': contract.id, 'status': contract.status},
        )
        sent += 1

    # 提示申请方：还在排队
    applicant_id = None
    waiting_status = (
        ContractModRequest.Status.SUBMITTED
        if contract.status == 'MOD_REVIEWING'
        else ContractModRequest.Status.APPLYING
    )
    mod = contract.mod_requests.filter(status=waiting_status).first()
    if mod is not None:
        applicant_id = mod.submitted_by if contract.status == 'MOD_REVIEWING' else mod.requested_by
        applicant_id = applicant_id or mod.requested_by
    applicant_id = applicant_id or contract.created_by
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

# 冻结超时：合同修改流程挂住（超管没批也没驳）时，到期自动解冻，避免全公司停摆
FREEZE_TIMEOUT_HOURS = settings.CONTRACT_FREEZE_TIMEOUT_HOURS

def expire_stale_freezes() -> int:
    """把超时未处理的冻结标记为已解冻（写 reason 留痕），返回解冻条数。"""
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(hours=FREEZE_TIMEOUT_HOURS)
    return (ContractFreeze.objects
            .filter(unfrozen_at__isnull=True, frozen_at__lt=cutoff)
            .update(unfrozen_at=timezone.now(),
                    reason=f'修改流程超过 {FREEZE_TIMEOUT_HOURS} 小时未处理，自动解冻'))

def freeze_contract(contract: Contract):
    """合同进入修改流程：冻结参与方公司的全部资源（哨兵 ``field_key='*'``）。

    落账本身不冻结，仅覆盖该合同修改期间；修改完成或驳回由 ``unfreeze_contract`` 解除。
    """
    label = contract.unified_number or contract.id
    companies = {p.get('companyId') for p in contract.parties if p.get('companyId')}
    for company_id in companies:
        ContractFreeze.objects.get_or_create(
            contract=contract, company_id=company_id, field_key=ALL_FIELDS, unfrozen_at__isnull=True,
            defaults={'reason': f'合同 {label} 修改中，资源冻结'},
        )

def unfreeze_contract(contract: Contract, reason: str = ''):
    now = timezone.now()
    contract.freezes.filter(unfrozen_at__isnull=True).update(unfrozen_at=now, reason=reason[:200])

def assert_field_writable(company_id, field_key):
    """手工/非合同写入路径守卫：公司有合同正在修改时，全部资源禁止修改。

    只要存在未解除的冻结行（``field_key='*'`` 或该字段本身）就说明修改流程进行中。
    """
    expire_stale_freezes()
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
    expire_stale_freezes()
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
