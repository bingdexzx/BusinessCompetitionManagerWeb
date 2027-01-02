"""合同引擎：状态机流转、检查、落账与回滚。

主链：create(DRAFT) → submit(check) → 各方按序 confirm → 编号 → 自动 execute → 再次 check → 落账。
修改链：审批 → 新版各方签署 → 回滚旧落账 → 重检查 → 重执行。
修改与终止流程冻结相关资源，超时只提醒。
补录：以所补录财年末备份快照为执行基准，落账后非财年定时器字段同步到当前值，
并按目标财年重算公式字段。
"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import json
import math
import logging
from apps.common import context as ctx
from apps.competition.contracts.audit import write_field_log
from apps.competition.contracts.errors import (
    CheckFailedError, ContractConflict, ContractError, ContractPermissionError,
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
from plugins_runtime import ops

logger = logging.getLogger(__name__)

__all__ = [
    'CheckFailedError', 'ContractError', 'ContractPermissionError',
    'apply_effects', 'rollback_round',
]
from .base import (  # noqa: F401  (re-export: 兼容既有引用路径)
    _assert_backfill_backup,
    _notify_companies_changed,
    load_contract_module,
    party_company_map,
    recompute_contract_companies,
)
from .freeze import (  # noqa: F401  (re-export: 兼容既有引用路径)
    ALL_FIELDS,
    OVERDUE_HOURS,
    OVERDUE_STATUSES,
    _assert_no_active_modification,
    assert_field_writable,
    freeze_contract,
    is_overdue,
    notify_overdue,
    unfreeze_contract,
)
from .inputs import (  # noqa: F401  (re-export: 兼容既有引用路径)
    LIST_PREFIX,
    REF_PREFIX,
    _enrich_list_value,
    _enrich_ref_value,
    _resolve_selection_item,
    _selection_id,
    _selection_item,
    _selection_quantity,
    _selection_table,
    _validate_inputs,
    _validate_list_input,
    _validate_ref_input,
    enrich_context_inputs,
)
from .context import (  # noqa: F401  (re-export: 兼容既有引用路径)
    _basis_value,
    _call_plugin,
    _pick_value,
    _read_value,
    basedata_item_details,
    basedata_links,
    build_context,
    company_context_data,
    material_region_prices,
    node_city_map,
    node_maps,
    node_region_map,
    record_check,
    region_context_data,
    run_apply,
    run_check_ex,
)
from .backfill import (  # noqa: F401  (re-export: 兼容既有引用路径)
    _backfill_region_effects,
    _backfill_region_sync,
    _backfill_region_sync_bases,
    _backfill_sync,
    _backfill_sync_bases,
    _backup_basis,
    _contract_basis,
    _refresh_backfill_snapshots,
    _rollback_backfill_region_sync,
    _write_base_value,
    rollback_backfill_sync,
)
from .permissions import can_represent, signing_managers, reversal_block
from .effects import (  # noqa: F401  (re-export: 兼容既有引用路径)
    _lock_company_field_rows,
    lock_resources,
    _write_value,
    apply_effects,
    rollback_round,
)

def comp_atomic():
    """比赛库事务：多库架构下事务必须落在比赛库连接上。"""
    return transaction.atomic(using=(ctx.get_competition_alias() or 'default'))

def lock_contract(contract: Contract) -> Contract:
    """取同一张合同的行锁（须在 comp_atomic() 内调用）。

    并发确认 / 重复提交 / 同时执行时，只有持锁请求能改写最新状态，避免「读-判-写」被两个请求同时穿过。
    """
    locked = (type(contract).objects
              .select_for_update()
              .filter(pk=contract.pk, deleted_at__isnull=True)
              .first())
    if locked is None:
        raise ContractError('合同不存在或已删除')
    return locked

def run_locked(contract: Contract, fn, *, expected_version=None, actor=None):
    """在比赛库事务内锁住合同行后执行 fn(locked)，并把最新状态回写到传入对象。

    检查失败留痕（record_check）与业务变更同事务会一起回滚：CheckFailedError 携带
    ``check_record`` 载荷时，在本事务回滚后用新事务补记，保证 append-only 账本不丢失败留痕。
    """
    try:
        with comp_atomic():
            locked = lock_contract(contract)
            if expected_version is not None and expected_version != locked.action_version:
                raise ContractConflict('合同或审批内容已变更，请刷新并核对后重新操作')
            if actor is not None and not actor.is_superuser and not any(
                    can_represent(actor, p.get('companyId')) for p in locked.parties):
                raise ContractPermissionError('当前参与方已变化，请刷新合同')
            result = fn(locked)
            if locked.overdue_notified_at and locked.status in OVERDUE_STATUSES:
                locked.overdue_notified_at = None
                locked.save(update_fields=['overdue_notified_at'])
            contract.refresh_from_db()
            return result
    except CheckFailedError as exc:
        payload = getattr(exc, 'check_record', None)
        if payload:
            try:
                with comp_atomic():
                    record_check(**payload)
            except Exception:  # noqa: BLE001 —— 留痕失败不掩盖原始业务错误
                logger.exception('检查失败留痕补记失败 contract=%s', contract.pk)
        raise

# 兼容别名（tests_engine 引用）：算子计算统一在 contracts.values.effect_after
_effect_after = effect_after

def generate_unified_number(contract: Contract, competition) -> str:
    """统一编号：比赛代码-FY财年-5位自增流水（如 49-FY0-00001）。"""
    comp_code = competition.code or str(competition.id)
    fy_part = f'FY{contract.fiscal_year.year}' if contract.fiscal_year_id else 'FY0'
    # 序列键 = 比赛 ID + 财年：比赛代码可被管理员改，用 ID 才不会改一次就重号
    seq_key = f'cid{competition.id}-{fy_part}'
    with comp_atomic():
        seq, _ = NumberSequence.objects.select_for_update().get_or_create(
            key=seq_key, defaults={'last_value': 0})
        seq.last_value += 1
        seq.save(update_fields=['last_value'])
    return f'{comp_code}-{fy_part}-{seq.last_value:05d}'

def _competition():
    from apps.global_.competitions.models import Competition
    return Competition.objects.get(pk=ctx.get_competition_id())

def _clean_parties(parties):
    if not isinstance(parties, list) or not parties or not all(
            isinstance(p, dict) and isinstance(p.get('role'), str)
            and type(p.get('companyId')) is int for p in parties):
        raise ContractError('请指定有效的参与方')
    return [dict(role=p['role'], companyId=p['companyId'], confirmOrder=i)
            for i, p in enumerate(parties)]


def create_contract(*, contract_type_key, plugin_version, name, parties, inputs,
                    user, is_backfill=False, fiscal_year=None):
    """T1：创建合同草稿；先校验输入并运行一次插件检查，通过后才保存。"""
    module = load_contract_module_simple(contract_type_key, plugin_version)
    if is_backfill and (not fiscal_year or fiscal_year.status != 'CLOSED'):
        raise ContractError('补录必须指定已关闭财年')
    if not is_backfill and fiscal_year and fiscal_year.status != 'OPEN':
        raise ContractError('普通合同只能选择开放财年')
    parties = _clean_parties(parties)
    problems = _validate_inputs(module, parties, inputs)
    if problems:
        raise ContractError('；'.join(problems))
    if fiscal_year is None and not is_backfill:
        # 默认挂当前进行中的财年（财务报表按财年行记录）
        from apps.competition.fiscal.models import FiscalYear
        fiscal_year = FiscalYear.objects.filter(status=FiscalYear.Status.OPEN).first()

    contract = Contract(
        contract_type_key=contract_type_key,
        plugin_version=plugin_version or getattr(module, '_registered_contract_version', ''),
        name=name or '',
        status=Contract.Status.BACKFILL_REVIEW if is_backfill else Contract.Status.DRAFT,
        parties=parties,
        inputs=inputs,
        is_backfill=is_backfill,
        fiscal_year=fiscal_year,
        created_by=user.id,
    )
    basis = _contract_basis(contract) if is_backfill else None
    check_problems, check_basis = run_check_ex(module, contract, basis=basis)
    if check_problems:
        # 创建失败不留合同；问题清单仍通过 details 返回给创建界面。
        exc = CheckFailedError('检查未通过：' + '；'.join(check_problems))
        exc.check_record = dict(contract=None, checkpoint='CREATE',
                                problems=check_problems, user=user, basis=check_basis)
        raise exc
    with comp_atomic():
        contract.save()
        record_check(contract, 'CREATE', check_problems, user=user, basis=check_basis)
    return contract

def load_contract_module_simple(contract_type_key, plugin_version):
    from apps.competition.contracts.services import contract_module_for
    return contract_module_for(contract_type_key, plugin_version)

def submit_contract(contract: Contract, *, user, expected_version=None):
    """T2：提交草稿（事务内锁合同行，防重复提交）。"""
    return run_locked(contract, lambda c: _submit_contract(c, user=user),
        expected_version=expected_version, actor=user)

def _archive_content(contract, user, action, **details):
    from apps.competition.audit.services import log_action
    log_action(action, actor=user, target=contract.pk, payload={
        'version': contract.action_version, 'name': contract.name,
        'inputs': contract.inputs, 'parties': contract.parties,
        'pluginVersion': contract.plugin_version, **details,
    })


def _submit_contract(contract: Contract, *, user):
    """T2：提交草稿，运行 check()（保证创建即能执行）。"""
    if contract.status != Contract.Status.DRAFT:
        raise ContractError(f'当前状态 {contract.status} 不允许提交')
    if not contract.is_backfill:
        contract.fiscal_year = _posting_year(contract, allow_gap=True)
    module = load_contract_module(contract)
    basis = None
    if contract.is_backfill:
        # 补录检查必须用「所补录财年末备份快照」，不能用当前值（当前值可能已被财年定时器按配置改过）
        basis = _contract_basis(contract)
    problems, check_basis = run_check_ex(module, contract, basis=basis)
    if problems:
        # 失败留痕由 run_locked 在回滚后补记（同事务记录会随回滚丢失）
        exc = CheckFailedError('检查未通过：' + '；'.join(problems))
        exc.check_record = dict(contract=contract, checkpoint='SUBMIT',
                                problems=problems, user=user, basis=check_basis)
        raise exc
    record_check(contract, 'SUBMIT', problems, user=user, basis=check_basis)  # 通过留痕
    contract.parties = _clean_parties(sorted(contract.parties, key=lambda p: p.get('confirmOrder', 0)))
    contract.status = Contract.Status.PENDING_PARTY
    contract.pending_party_index = 0
    contract.save(update_fields=['status', 'parties', 'fiscal_year', 'pending_party_index', 'updated_at'])
    _archive_content(contract, user, 'CONTRACT_SIGNING_CONTENT')
    _notify_pending_party(contract)
    return contract

def _posting_year(contract, *, allow_gap=False):
    """与开关财年用同一把事务锁，普通合同可并行，禁止写入关账期。"""
    from apps.competition.fiscal.models import FiscalYear
    connection = transaction.get_connection(ctx.get_competition_alias() or 'default')
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock_shared(hashtext('gipfel.fiscal.transition'), 0)")
        if not cursor.fetchone()[0]:
            raise ContractError('正在切换财年，请稍后重试')
    if contract.is_backfill:
        return contract.fiscal_year
    opened = FiscalYear.objects.filter(status=FiscalYear.Status.OPEN).order_by('-year').first()
    if contract.fiscal_year_id:
        if not opened or opened.pk != contract.fiscal_year_id:
            raise ContractError('合同所属财年已关闭，请在当前财年重新创建合同或申请补录')
    elif opened and (contract.posted_at or contract.numbered_at):
        raise ContractError('无财年合同已跨期，无法安全变更，请核对结转或重新创建合同')
    elif not opened and not allow_gap and FiscalYear.objects.exists():
        raise ContractError('当前没有开放财年，请先开启财年或申请补录')
    return opened


def confirm_party(contract: Contract, *, user, party_role=None, expected_version=None):
    """T3/T4：参与方按顺序确认（事务内锁合同行，防双击重复确认）。"""
    result = run_locked(
        contract, lambda c: _confirm_party(c, user=user, party_role=party_role),
        expected_version=expected_version)
    # 先提交签署记录、编号和失败状态，再把执行错误交给接口展示。
    if isinstance(result, ContractError):
        result.signature_saved = True
        raise result
    return result

def _current_signer(contract, user):
    """锁内统一校验确认与拒签，避免并发推进后仍按旧角色签署。"""
    mod = None
    if contract.status == Contract.Status.MOD_SIGNING:
        mod = contract.mod_requests.get(status=ContractModRequest.Status.SIGNING)
    elif contract.status != Contract.Status.PENDING_PARTY:
        raise ContractError(f'当前状态 {contract.status} 不允许签署')
    index = contract.pending_party_index
    parties = mod.proposed_parties if mod else sorted(contract.parties, key=lambda p: p.get('confirmOrder', 0))
    if index >= len(parties):
        raise ContractError('确认链已结束')
    current = parties[index]
    if not can_represent(user, current.get('companyId')):
        raise ContractPermissionError('你无权代表当前待签方')
    return mod, parties, index, current


def _confirm_party(contract: Contract, *, user, party_role=None):
    """T3：参与方按顺序确认；T4：确认链完成 → 生成统一编号并自动执行。"""
    mod, parties, index, current = _current_signer(contract, user)
    if party_role and party_role != current['role']:
        raise ContractError(f'当前等待 {current["role"]} 确认，不能由 {party_role} 确认')
    posting_year = _posting_year(contract)
    if posting_year and not contract.fiscal_year_id:
        contract.fiscal_year = posting_year
        contract.save(update_fields=['fiscal_year'])
    snapshot = ctx.get_device_snapshot() or {}
    ContractConfirmation.objects.create(
        contract=contract,
        modification=mod,
        party_role=current['role'],
        company_id=current.get('companyId'),
        confirmed_by=user.id,
        confirmed_by_username=user.username,
        confirmed_at=timezone.now(),
        device_snapshot=snapshot,
        ip=snapshot.get('ip'),
        trace_id=ctx.get_trace_id() or '',
    )
    current['confirmAt'] = timezone.now().isoformat()
    current['confirmedBy'] = user.username
    contract.pending_party_index = index + 1
    if mod:
        mod.save(update_fields=['proposed_parties', 'updated_at'])
        if index + 1 < len(parties):
            contract.save(update_fields=['pending_party_index', 'updated_at'])
            _notify_pending_party(contract, parties)
        else:
            _activate_modification(contract, mod, user)
        return contract
    contract.parties = parties

    if index + 1 < len(parties):
        contract.status = Contract.Status.PENDING_PARTY
        contract.save(update_fields=['parties', 'pending_party_index', 'status', 'updated_at'])
        _notify_pending_party(contract)
        return contract

    contract.fiscal_year = posting_year
    contract.status = Contract.Status.PENDING_EXEC
    contract.save(update_fields=['parties', 'pending_party_index', 'fiscal_year', 'status', 'updated_at'])
    return _auto_number_and_execute(contract)

def reject_party(contract: Contract, *, user, reason: str = '', expected_version=None):
    """T3'：当前方拒绝确认 → 退回草稿或保留原合同（事务内锁合同行）。"""
    return run_locked(contract, lambda c: _reject_party(c, user=user, reason=reason),
                      expected_version=expected_version)

def _reject_party(contract: Contract, *, user, reason: str = ''):
    mod, _, _, party = _current_signer(contract, user)
    if mod:
        mod.status = ContractModRequest.Status.CANCELLED
        mod.content_review_note += f'\n{user.username} 拒签：{reason}'
        mod.save(update_fields=['status', 'content_review_note', 'updated_at'])
        contract.status = Contract.Status.POSTED
        contract.pending_party_index = len(contract.parties)
        contract.save(update_fields=['status', 'pending_party_index', 'updated_at'])
        unfreeze_contract(contract, reason='新版拒签，保留原合同')
        _notify_mod_parties(contract, '新版合同被拒签', '原合同继续生效')
        return contract

    parties = [dict(p) for p in (contract.parties or [])]
    for entry in parties:
        entry.pop('confirmAt', None)
        entry.pop('confirmedBy', None)
        if entry.get('role') == party.get('role'):
            entry['rejectedAt'] = timezone.now().isoformat()
            entry['rejectedBy'] = user.username
            entry['rejectReason'] = reason or ''

    contract.parties = parties
    contract.status = Contract.Status.DRAFT
    contract.pending_party_index = 0
    contract.save(update_fields=['parties', 'status', 'pending_party_index', 'updated_at'])

    from apps.competition.messages.services import send_message

    label = contract.unified_number or (contract.name or f'合同 #{contract.id}')
    send_message(
        contract.created_by, kind='CONTRACT_REJECTED',
        title=f'合同 {label} 被拒绝确认',
        body=f'{user.username}（{party.get("role")}）拒绝确认：{reason or "未填写原因"}；'
             f'合同已退回草稿，可修改后重新提交',
        payload={'contractId': contract.id},
    )
    return contract

def update_draft(contract: Contract, *, user, name=None, parties=None, inputs=None, expected_version=None):
    """草稿编辑（事务内锁合同行）。"""
    return run_locked(
        contract,
        lambda c: _update_draft(c, user=user, name=name, parties=parties, inputs=inputs),
        expected_version=expected_version, actor=user)

def _update_draft(contract: Contract, *, user, name=None, parties=None, inputs=None):
    """草稿编辑（拒绝后重提的配套入口）：只有草稿态可改，且校验输入项与参与方。"""
    if contract.status != Contract.Status.DRAFT:
        raise ContractError(f'当前状态 {contract.status} 不允许编辑，只有草稿可以修改')
    if contract.fiscal_year_id and not contract.is_backfill:
        _posting_year(contract)
    module = load_contract_module(contract)
    from apps.competition.companies.models import Company
    new_parties = _clean_parties(parties if parties is not None else contract.parties)
    ids = {p['companyId'] for p in new_parties}
    if Company.objects.filter(pk__in=ids).count() != len(ids):
        raise ContractError('参与公司不存在')
    for entry in new_parties:
        entry.pop('rejectedAt', None)
        entry.pop('rejectedBy', None)
        entry.pop('rejectReason', None)
    new_inputs = inputs if inputs is not None else (contract.inputs or {})
    problems = _validate_inputs(module, new_parties, new_inputs)
    if problems:
        raise ContractError('；'.join(problems))

    update_fields = ['inputs', 'parties', 'updated_at']
    if contract.is_backfill and (new_inputs != contract.inputs or
            new_parties != _clean_parties(contract.parties) or
            (name is not None and name != contract.name)):
        contract.status = Contract.Status.BACKFILL_REVIEW
        contract.overdue_notified_at = None
        update_fields.extend(['status', 'overdue_notified_at'])
    contract.inputs = new_inputs
    contract.parties = new_parties
    if name is not None:
        contract.name = str(name)[:200]
        update_fields.append('name')
    contract.save(update_fields=update_fields)
    return contract

def _auto_number_and_execute(contract: Contract):
    """编号补完后自动执行（T4/T5/T10）：编号 → 执行 → 再次检查 → 落账。"""
    competition = _competition()
    if not contract.unified_number:
        contract.unified_number = generate_unified_number(contract, competition)
        contract.numbered_at = timezone.now()
        contract.save(update_fields=['unified_number', 'numbered_at', 'updated_at'])
    try:
        execute_and_post(contract)
    except Exception as exc:
        if not isinstance(exc, ContractError):
            logger.exception('合同自动执行失败 contract=%s', contract.pk)
            exc = ContractError('执行失败，请检查后台日志后重试')
        contract.status = Contract.Status.EXEC_FAILED
        contract.save(update_fields=['status', 'updated_at'])
        from apps.competition.messages.services import send_message
        from functools import partial
        transaction.on_commit(
            partial(send_message, contract.created_by, kind='CONTRACT_EXEC_FAILED',
                    title=f'合同 {contract.unified_number} 自动执行失败',
                    body=str(exc), payload={'contractId': contract.id}),
            using=ctx.get_competition_alias(), robust=True,
        )
        return exc
    return contract

def return_to_draft(contract: Contract, *, user, expected_version):
    """仅首次执行失败可退回。历史确认记录和统一编号保留。"""
    def reset(locked):
        if locked.status != Contract.Status.EXEC_FAILED or locked.posted_at or locked.effects.exists():
            raise ContractError('仅执行失败且从未落账的合同可以退回修改')
        _posting_year(locked)
        _archive_content(locked, user, 'CONTRACT_RETURN_DRAFT')
        locked.parties = _clean_parties(sorted(locked.parties, key=lambda p: p.get('confirmOrder', 0)))
        locked.pending_party_index = 0
        locked.overdue_notified_at = None
        locked.status = Contract.Status.DRAFT
        locked.save(update_fields=['parties', 'pending_party_index', 'overdue_notified_at',
                                   'status', 'updated_at'])
        return locked

    return run_locked(contract, reset, expected_version=expected_version, actor=user)


def retry_execute(contract: Contract, *, user, expected_version=None):
    """EXEC_FAILED → 重试执行：不重新生成统一编号（编号已存在），重跑 execute_and_post。"""

    def _impl(locked: Contract):
        if locked.status != Contract.Status.EXEC_FAILED:
            raise ContractError(f'当前状态 {locked.status} 不允许重试执行')
        locked.status = Contract.Status.PENDING_EXEC
        locked.save(update_fields=['status', 'updated_at'])
        return execute_and_post(locked, operator=user)

    return run_locked(contract, _impl,
        expected_version=expected_version, actor=user)

def _record_version(contract):
    contract.versions.get_or_create(
        round_no=contract.round_no,
        defaults=dict(name=contract.name, plugin_version=contract.plugin_version,
                      inputs=contract.inputs, parties=contract.parties, posted_at=contract.posted_at))


def _execute(contract: Contract, *, operator, source: str, recheck_error: str):
    """执行 = apply 改写 + 再次检查 + 落账（须在调用方事务内执行）。

    ``recheck_error`` 为再次检查未通过时的错误前缀（首落账 / 修改后重落账文案不同）。
    """
    posting_fy = _posting_year(contract)
    lock_resources(contract)
    _assert_no_active_modification(contract)
    if contract.is_backfill:
        _assert_backfill_backup(contract)
    if not contract.fiscal_year_id and posting_fy:
        contract.fiscal_year = posting_fy
        contract.save(update_fields=['fiscal_year', 'updated_at'])
    try:
        module = load_contract_module(contract)
    except ValueError as exc:
        raise ContractError(str(exc)) from exc
    basis = None
    if contract.is_backfill and contract.fiscal_year_id:
        basis = _contract_basis(contract)

    effects = run_apply(module, contract, basis=basis)
    contract.status = Contract.Status.EXECUTED
    contract.executed_at = timezone.now()
    contract.save(update_fields=['status', 'executed_at', 'updated_at'])

    problems, check_basis = run_check_ex(module, contract, basis=basis)
    if problems:
        # 失败留痕由 run_locked / execute_and_post 在回滚后补记（同事务记录会随回滚丢失）
        exc = CheckFailedError(recheck_error + '；'.join(problems))
        exc.check_record = dict(contract=contract, checkpoint='RECHECK',
                                problems=problems, user=operator, basis=check_basis)
        raise exc
    record_check(contract, 'RECHECK', problems, user=operator, basis=check_basis)

    # 补录同步基准必须在落账前取：此时目标财年行尚未被本次补录改写。
    sync_bases = (
        _backfill_sync_bases(contract, effects) if contract.is_backfill else None
    )
    region_sync_bases = (
        _backfill_region_sync_bases(contract, effects)
        if contract.is_backfill else None
    )
    effect_rows = apply_effects(
        contract, effects, source=source, operator=operator, basis=basis)
    if contract.is_backfill:
        _backfill_sync(
            contract, effects, operator, bases=sync_bases,
            effect_rows=effect_rows)
        _backfill_region_sync(
            contract, effects, operator, bases=region_sync_bases,
            effect_rows=effect_rows)
        contract.backfill_sync_tracked = True
    # 落账即重算公式字段：派生值（如贷款额度=现金×0.5）实时重算；补录按目标财年重算
    changed_fields = {}
    historical_formulas = {}
    recompute_after_post(
        contract, operator=operator, changed_fields=changed_fields,
        historical_formulas=historical_formulas)
    # 补录刷新目标财年快照。
    _refresh_backfill_snapshots(
        contract, changed_fields=changed_fields, historical_formulas=historical_formulas,
        update_backup=not contract.is_backfill,
    )

    contract.status = Contract.Status.POSTED
    contract.posted_at = timezone.now()
    update_fields = ['status', 'posted_at', 'updated_at']
    if contract.is_backfill:
        update_fields.append('backfill_sync_tracked')
    contract.save(update_fields=update_fields)
    _record_version(contract)

def execute_and_post(contract: Contract, *, operator=None):
    """PENDING_EXEC → EXECUTED(apply) → 再次检查 → POSTED(落账)；整体一个事务，失败不落半账。"""
    source = FieldLog.Source.CONTRACT_REPOST if contract.round_no else FieldLog.Source.CONTRACT_POST
    operator = operator or _actor(contract)
    original = contract  # 调用方持有的实例：执行完把最新状态同步回去
    try:
        with comp_atomic():
            # 并发/重复点击防护：同一张合同同一时刻只允许一个执行流
            contract = lock_contract(contract)
            if contract.status != Contract.Status.PENDING_EXEC:
                raise ContractError(
                    f'当前状态 {contract.get_status_display()} 不允许执行（可能已落账）')
            _execute(contract, operator=operator, source=source,
                     recheck_error='落账前再次检查未通过：')
    except CheckFailedError as exc:
        # 检查失败 → 整个事务回滚（不落半账）；失败留痕在此补记（回滚会连带撤销库内记录）
        record_check(contract, 'RECHECK', [str(exc)], user=operator)
        raise
    finally:
        original.refresh_from_db()
    return contract

def _actor(contract: Contract):
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(pk=contract.created_by).first()

def _verify_impact(contract, user, expected, confirm_negative):
    blocked = reversal_block(contract)
    if blocked:
        raise ContractError(blocked)
    if expected is None and not user.is_superuser:
        return  # 内部申请不直接改账，审批时仍须核对完整影响。
    lock_resources(contract, rollback=True)
    preview = termination_preview(contract, user)
    if expected is not None and preview['impactVersion'] != expected:
        raise ContractConflict('回滚影响已变化，请重新预览后再确认')
    if user.is_superuser and preview['negativeImpact'] and not (expected and confirm_negative is True):
        raise ContractError('撤销将产生或扩大负余额，请核对预览并确认风险')


def terminate_contract(contract: Contract, *, user, reason: str = '', expected_version=None, impact_version=None, confirm_negative=False):
    def start(c):
        from apps.competition.messages.services import notify_competition_super_admins
        if c.status == Contract.Status.CANCELLED:
            raise ContractError('合同已终止，无需重复操作')
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 200:
            raise ContractError('请填写 1 至 200 字的终止原因')
        if not user.is_superuser and not any(can_represent(user, p['companyId']) for p in c.parties):
            raise ContractPermissionError('只有参与方或超级管理员可以终止合同')
        if c.status == Contract.Status.TERM_REVIEW:
            raise ContractError('已有终止申请，请先审核')
        if c.status.startswith('MOD_'):
            if not user.is_superuser:
                raise ContractPermissionError('请先结束修改流程，再申请终止')
            if not impact_version:
                raise ContractError('请先预览终止影响')
            _posting_year(c)
            _verify_impact(c, user, impact_version, confirm_negative)
        elif c.status == Contract.Status.POSTED:
            _posting_year(c)
            _verify_impact(c, user, impact_version, confirm_negative)
            if not user.is_superuser:
                lock_resources(c)
                c.mod_requests.create(requested_by=user.pk, requested_by_username=user.username,
                                      reason=reason.strip(), is_termination=True)
                c.status = Contract.Status.TERM_REVIEW
                c.overdue_notified_at = None
                c.save(update_fields=['status', 'updated_at', 'overdue_notified_at'])
                freeze_contract(c)
                notify_competition_super_admins(kind='CONTRACT_TERM_REVIEW',
                    title=f'合同 {c.unified_number} 申请终止', body=reason, payload={'contractId': c.pk})
                return c
        elif not user.is_superuser and (c.posted_at or c.status.startswith('MOD_') or c.effects.exists()):
            raise ContractError('请先结束修改流程，再申请终止')
        return _terminate_contract(c, user=user, reason=reason.strip())
    return run_locked(contract, start, expected_version=expected_version)


def review_termination(contract, *, user, approve, note, expected_version, impact_version=None, confirm_negative=False):
    def review(c):
        if not user.is_superuser or c.status != Contract.Status.TERM_REVIEW:
            raise ContractError('当前无法审核终止申请')
        if approve:
            _posting_year(c)
            _verify_impact(c, user, impact_version, confirm_negative)
        mod = c.mod_requests.get(is_termination=True, status=ContractModRequest.Status.APPLYING)
        mod.reviewed_by, mod.reviewed_at, mod.review_note = user.pk, timezone.now(), note
        mod.status = ContractModRequest.Status.APPROVED if approve else ContractModRequest.Status.REJECTED
        mod.save()
        if approve:
            return _terminate_contract(c, user=user, reason=mod.reason)
        c.status = Contract.Status.POSTED
        c.save(update_fields=['status', 'updated_at'])
        unfreeze_contract(c, reason='终止申请被驳回')
        _notify_mod_parties(c, '终止申请被驳回', note or '原合同继续生效')
        return c
    return run_locked(contract, review, expected_version=expected_version)

DELETABLE_STATUSES = {
    Contract.Status.DRAFT,
    Contract.Status.PENDING_PARTY,
    Contract.Status.PENDING_EXEC,
    Contract.Status.EXEC_FAILED,
}


def delete_contract(contract: Contract, *, user, expected_version=None):
    """只允许软删除从未落账的合同，旧客户端的回滚参数不能改变此规则。"""
    def _impl(locked: Contract):
        if locked.status == Contract.Status.POSTED or locked.posted_at or locked.effects.exists():
            raise ContractError('已落账合同不能删除，请使用终止合同并保留历史记录')
        if locked.status not in DELETABLE_STATUSES:
            raise ContractError(f'当前状态 {locked.get_status_display()} 不允许删除')
        unfreeze_contract(locked, reason='合同删除')
        locked.deleted_at = timezone.now()
        locked.save(update_fields=['deleted_at', 'updated_at'])
        return locked

    return run_locked(contract, _impl,
        expected_version=expected_version, actor=user)

def _rollback_active(contract, user):
    if contract.effects.filter(round_no=contract.round_no).exists():
        _posting_year(contract)
        lock_resources(contract, rollback=True)
        rollback_round(contract, operator=user, round_no=contract.round_no)
        rollback_backfill_sync(contract, operator=user)


def termination_preview(contract, user):
    """在独立保存点试算，读取实际字段差异后撤销写入与提交回调。"""
    from apps.common.authority import audit_company_ids
    from apps.competition.regions.models import RegionFieldValue
    from .permissions import available_actions

    with comp_atomic():
        current = lock_contract(contract)
        if 'previewTermination' not in available_actions(current, user):
            raise ContractPermissionError('当前未开放终止预览')
        _posting_year(current)
        lock_resources(current, rollback=True)
        scope = audit_company_ids(user, ctx.get_competition_id())
        effects = current.effects.filter(round_no=current.round_no)
        companies = set(effects.values_list('company_id', flat=True))
        regions = set(effects.exclude(region_id=None).values_list('region_id', flat=True))
        if '*' not in scope:
            companies.intersection_update(scope)
            regions.clear()

        def snapshot():
            values = {}
            for kind, rows, target in (
                ('公司', CompanyFieldValue.objects.filter(company_id__in=companies), 'company'),
                ('区域', RegionFieldValue.objects.filter(region_id__in=regions), 'region'),
            ):
                for pk, name, fy, field, value in rows.values_list(
                        target + '_id', target + '__name', 'fiscal_year__year', 'field_key', 'value'):
                    values[(kind, pk, name, fy, field)] = value
            return values

        before = snapshot()
        prior = _contract_basis(current, include_current=True) if current.is_backfill else None
        _rollback_active(current, user)
        after = snapshot()
        changes = []
        for key in sorted(before.keys() | after.keys(), key=str):
            if before.get(key) != after.get(key):
                kind, pk, name, fy, field = key
                changes.append(dict(kind=kind, targetId=pk, name=name, fiscalYear=fy, field=field,
                                    before=before.get(key), after=after.get(key)))
        if current.is_backfill:
            historical = _contract_basis(current)
            values = {}
            for effect in effects.filter(company_id__in=companies, region_id=None).select_related('company').order_by('pk'):
                if (effect.definition_snapshot or {}).get('data_table') != 'ENTITY':
                    continue
                key = (effect.company_id, effect.company.name, effect.field_key)
                values[key] = prior.get(key[0], {}).get(key[2], 0)
            for (pk, name, field), value in values.items():
                restored = historical.get(pk, {}).get(field, 0)
                if value != restored:
                    changes.append(dict(kind='历史额度', targetId=pk, name=name, fiscalYear=current.fiscal_year.year,
                                        field=field, before=value, after=restored))
        import hashlib
        import json
        impact = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()
        negative = any(type(r['after']) in (int, float) and r['after'] < 0 and
                       (type(r['before']) not in (int, float) or r['after'] < r['before'])
                       for r in changes)
        result = dict(actionVersion=current.action_version, changes=changes, partial='*' not in scope,
                      impactVersion=impact, negativeImpact=negative)
        transaction.set_rollback(True, using=ctx.get_competition_alias())
    return result


def _terminate_contract(contract: Contract, *, user, reason: str = ''):
    if contract.status == Contract.Status.CANCELLED:
        raise ContractError('合同已终止，无需重复操作')
    if contract.posted_at or contract.status in (Contract.Status.POSTED, Contract.Status.TERM_REVIEW):
        _posting_year(contract)
        _record_version(contract)
    _rollback_active(contract, user)
    open_mods = contract.mod_requests.filter(
        status__in=[
            ContractModRequest.Status.APPLYING,
            ContractModRequest.Status.EDITING,
            ContractModRequest.Status.SUBMITTED,
            ContractModRequest.Status.SIGNING,
        ],
    )
    for mod in open_mods:
        if mod.status == ContractModRequest.Status.SUBMITTED:
            mod.content_review_note = '合同终止，自动取消'
        else:
            mod.review_note = '合同终止，自动取消'
        mod.status = ContractModRequest.Status.CANCELLED
        mod.save(update_fields=[
            'status', 'review_note', 'content_review_note', 'updated_at',
        ])
    unfreeze_contract(contract, reason='合同终止，资源解冻')

    contract.status = Contract.Status.CANCELLED
    contract.cancelled_at = timezone.now()
    contract.cancelled_by_username = user.username
    contract.cancel_reason = (reason or '')[:200]
    contract.save(update_fields=['status', 'cancelled_at', 'cancelled_by_username',
                                 'cancel_reason', 'updated_at'])

    from apps.competition.messages.services import send_message

    label = contract.unified_number or contract.name or f'合同 #{contract.id}'
    recipients = {contract.created_by}
    if contract.created_by:
        recipients.discard(0)
    for company_id in {p.get('companyId') for p in contract.parties if p.get('companyId')}:
        from apps.common.authority import company_strict_actor_ids
        recipients |= company_strict_actor_ids(company_id)
    # 只给真实存在的账号发（历史导入合同的 created_by 可能是占位 ID）
    from django.contrib.auth import get_user_model

    existing = set(get_user_model().objects.filter(
        id__in=[u for u in recipients if u]).values_list('id', flat=True))
    for uid in sorted(existing):
        send_message(
            uid, kind='CONTRACT_TERMINATED',
            title=f'合同 {label} 已终止',
            body=f'{user.username} 终止了该合同：{reason or "未填写原因"}',
            payload={'contractId': contract.id},
        )
    return contract

def recompute_after_post(contract: Contract, *, operator=None,
                         changed_fields=None, historical_formulas=None):
    """落账后重算受影响公司的公式字段（公式实时重算，落账即自洽）。"""
    return recompute_contract_companies(
        contract, operator=operator, changed_fields=changed_fields,
        historical_formulas=historical_formulas)

def request_modify(contract: Contract, *, user, reason: str, expected_version=None):
    """T6：任意一方申请修改（事务内锁合同行）。"""
    return run_locked(contract, lambda c: _request_modify(c, user=user, reason=reason),
        expected_version=expected_version, actor=user)

def _request_modify(contract: Contract, *, user, reason: str):
    """T6：任意一方申请修改（须填写申请理由）。"""
    if contract.status != Contract.Status.POSTED:
        raise ContractError(f'当前状态 {contract.status} 不允许申请修改')
    _posting_year(contract)
    if not (reason or '').strip():
        raise ContractError('申请理由必填')
    blocked = reversal_block(contract)
    if blocked:
        raise ContractError(blocked)
    lock_resources(contract)
    mod = ContractModRequest.objects.create(
        contract=contract, requested_by=user.id, requested_by_username=user.username,
        reason=reason.strip(), status=ContractModRequest.Status.APPLYING,
    )
    contract.status = Contract.Status.MOD_APPLYING
    contract.overdue_notified_at = None
    contract.save(update_fields=['status', 'updated_at', 'overdue_notified_at'])
    # 进入修改流程时按生效轮次的效果范围冻结资源
    freeze_contract(contract)
    from apps.competition.messages.services import notify_competition_super_admins
    notify_competition_super_admins(
        kind='CONTRACT_MOD_APPLYING',
        title=f'合同 {contract.unified_number or contract.id} 申请修改',
        body=f'{user.username} 申请修改合同：{reason.strip()}',
        payload={'contractId': contract.id, 'modRequestId': mod.id},
    )
    return mod

def withdraw_request(contract, *, user, expected_version):
    def cancel(c):
        mod = c.mod_requests.filter(status__in=['APPLYING', 'EDITING', 'SUBMITTED', 'SIGNING']).first()
        if not mod or c.status not in ('TERM_REVIEW', 'MOD_APPLYING', 'MOD_EDITING', 'MOD_REVIEWING', 'MOD_SIGNING'):
            raise ContractError('当前没有可撤销的申请')
        if not user.is_superuser and mod.requested_by != user.pk:
            raise ContractPermissionError('仅发起人或超级管理员可撤销申请')
        mod.status = ContractModRequest.Status.CANCELLED
        mod.content_review_note += f'\n{user.username} 撤销申请'
        mod.save(update_fields=['status', 'content_review_note', 'updated_at'])
        c.status = Contract.Status.POSTED
        c.pending_party_index = len(c.parties)
        c.save(update_fields=['status', 'pending_party_index', 'updated_at'])
        unfreeze_contract(c, reason=f'{user.username} 撤销申请')
        _notify_mod_parties(c, '合同申请已撤销', '原合同继续生效')
        return c
    return run_locked(contract, cancel, expected_version=expected_version)


def review_modify(contract: Contract, *, user, approve: bool, note: str = '', expected_version=None):
    """T7/T7'：超级管理员审核修改申请（事务内锁合同行）。"""
    return run_locked(
        contract, lambda c: _review_modify(c, user=user, approve=approve, note=note),
        expected_version=expected_version)

def _review_modify(contract: Contract, *, user, approve: bool, note: str = ''):
    """超级管理员审核：先审“修改申请”，再审“最终修改内容”。"""
    if contract.status == Contract.Status.MOD_REVIEWING:
        return _review_modify_content(contract, user=user, approve=approve, note=note)
    return _review_modify_request(contract, user=user, approve=approve, note=note)

def _review_modify_request(contract: Contract, *, user, approve: bool, note: str = ''):
    """T7 / T7'：超级管理员审核修改申请。"""
    if contract.status != Contract.Status.MOD_APPLYING:
        raise ContractError(f'当前状态 {contract.status} 不在修改申请中')
    mod = contract.mod_requests.filter(status=ContractModRequest.Status.APPLYING).first()
    if mod is None:
        raise ContractError('没有待审核的修改申请')
    mod.reviewed_by = user.id
    mod.reviewed_at = timezone.now()
    mod.review_note = note or ''
    if approve:
        mod.status = ContractModRequest.Status.EDITING
        mod.save()
        contract.status = Contract.Status.MOD_EDITING
        contract.save(update_fields=['status', 'updated_at'])
        # 修改期间保持冻结：只有本合同自己的修改流程能改字段
    else:
        mod.status = ContractModRequest.Status.REJECTED
        mod.save()
        contract.status = Contract.Status.POSTED
        contract.save(update_fields=['status', 'updated_at'])
        unfreeze_contract(contract, reason='修改申请被驳回，资源解冻')
    _notify_mod_parties(contract, f'修改申请{"已通过" if approve else "已被驳回"}',
                        f'审核人 {user.username}：{note or ("通过" if approve else "驳回")}')
    return mod

def _review_modify_content(contract: Contract, *, user, approve: bool, note: str = ''):
    """T8'：超级管理员审核申请方提交的最终修改内容。

    驳回后回到 MOD_EDITING，通过后进入 MOD_SIGNING，暂不改变原合同。
    """
    if contract.status != Contract.Status.MOD_REVIEWING:
        raise ContractError(f'当前状态 {contract.status} 不在修改内容审核中')
    mod = contract.mod_requests.filter(status=ContractModRequest.Status.SUBMITTED).first()
    if mod is None:
        raise ContractError('没有待审核的修改内容')
    now = timezone.now()
    _archive_content(contract, user, 'CONTRACT_CONTENT_DECISION', requestId=mod.pk,
                     inputs=mod.proposed_inputs, parties=mod.proposed_parties,
                     submittedAt=mod.submitted_at.isoformat() if mod.submitted_at else None,
                     submittedBy=mod.submitted_by_username, approve=approve, note=note)
    if not approve:
        mod.status = ContractModRequest.Status.EDITING
        mod.content_reviewed_by = user.id
        mod.content_reviewed_by_username = user.username
        mod.content_reviewed_at = now
        mod.content_review_note = note or ''
        mod.save(update_fields=[
            'status', 'content_reviewed_by', 'content_reviewed_by_username',
            'content_reviewed_at', 'content_review_note', 'updated_at',
        ])
        contract.status = Contract.Status.MOD_EDITING
        contract.save(update_fields=['status', 'updated_at'])
        _notify_mod_parties(
            contract, '修改内容被驳回',
            f'审核人 {user.username}：{note or "请修改后重新提交"}')
        return mod

    _posting_year(contract)
    new_inputs = mod.proposed_inputs if mod.proposed_inputs is not None else contract.inputs
    new_parties = mod.proposed_parties if mod.proposed_parties is not None else contract.parties
    lock_resources(contract, proposed=new_parties, rollback=True)
    module = load_contract_module(contract)
    problems = _validate_inputs(module, new_parties, new_inputs)
    if problems:
        raise ContractError('修改内容校验失败：' + '；'.join(problems))

    mod.content_reviewed_by = user.id
    mod.content_reviewed_by_username = user.username
    mod.content_reviewed_at = now
    mod.content_review_note = note or ''
    freeze_contract(contract, proposed=new_parties)
    mod.status = ContractModRequest.Status.SIGNING
    mod.proposed_parties = [
        {'role': p['role'], 'companyId': p['companyId'], 'confirmOrder': i}
        for i, p in enumerate(new_parties)]
    if not mod.proposed_parties:
        raise ContractError('修改后至少需要一位参与方')
    mod.save()
    contract.pending_party_index = 0
    contract.status = Contract.Status.MOD_SIGNING
    contract.save(update_fields=['pending_party_index', 'status', 'updated_at'])
    _notify_pending_party(contract, mod.proposed_parties)
    return mod


def _activate_modification(contract, mod, operator):
    """末方签署、回滚旧轮次与落账新版本必须共同提交。"""
    new_inputs = mod.proposed_inputs if mod.proposed_inputs is not None else contract.inputs
    new_parties = mod.proposed_parties
    lock_resources(contract, proposed=new_parties, rollback=True)
    try:
        with comp_atomic():
            previous = {p['companyId'] for p in contract.parties}
            old_round = contract.round_no
            _record_version(contract)
            contract.inputs = new_inputs
            contract.parties = new_parties
            contract.status = Contract.Status.PENDING_EXEC
            contract.round_no += 1
            contract.save(update_fields=['inputs', 'parties', 'status', 'pending_party_index', 'round_no', 'updated_at'])
            rollback_round(contract, operator=operator, round_no=old_round)  # 回滚旧落账
            # 补录修改：旧轮次同步到「当前数据」的部分也一并撤回，避免改掉效果字段后留下脏同步值
            rollback_backfill_sync(contract, operator=operator, round_no=old_round)
            mod.status = ContractModRequest.Status.APPROVED
            mod.save(update_fields=['status', 'updated_at'])
            _execute_after_modify(contract)
            removed = previous - {p['companyId'] for p in new_parties}
            if removed:
                from apps.competition.messages.services import send_message
                for uid in set().union(*(signing_managers(cid) for cid in removed)):
                    send_message(uid, kind='CONTRACT_MOD', title='合同参与方变更',
                                 body=f'合同 {contract.unified_number} 新版生效，原参与方已变更。',
                                 payload={'contractId': contract.pk})
    except CheckFailedError as exc:
        # 保存点回滚不会恢复内存对象。由 run_locked 在外层回滚后补记一次。
        if getattr(exc, 'check_record', None):
            exc.check_record['round_no'] = old_round
        raise
    return mod

def submit_changes(contract: Contract, *, user, inputs=None, parties=None, expected_version=None):
    """T8：申请方提交最终修改内容（暂存并进入待审核，不落账）。"""
    return run_locked(
        contract,
        lambda c: _stage_changes(c, user=user, inputs=inputs, parties=parties),
        expected_version=expected_version, actor=user)

def _stage_changes(contract: Contract, *, user, inputs=None, parties=None):
    """T8：校验并暂存最终修改内容，等待超级管理员审核。"""
    if contract.status != Contract.Status.MOD_EDITING:
        raise ContractError(f'当前状态 {contract.status} 不允许提交修改')
    mod = contract.mod_requests.filter(status=ContractModRequest.Status.EDITING).first()
    if mod is None:
        raise ContractError('没有进行中的修改流程')

    new_inputs = inputs if inputs is not None else contract.inputs
    new_parties = parties if parties is not None else contract.parties
    from apps.competition.companies.models import Company
    if not isinstance(new_parties, list) or not new_parties or not all(
            isinstance(p, dict) and type(p.get('companyId')) is int for p in new_parties):
        raise ContractError('请指定有效的参与公司')
    ids = {p['companyId'] for p in new_parties}
    if Company.objects.filter(pk__in=ids).count() != len(ids):
        raise ContractError('参与公司不存在')
    new_parties = [dict(role=p.get('role'), companyId=p['companyId'], confirmOrder=i)
                   for i, p in enumerate(new_parties)]
    if new_inputs == contract.inputs and [(p['role'], p['companyId']) for p in new_parties] == [
            (p['role'], p['companyId']) for p in contract.parties]:
        raise ContractError('未修改输入或参与方')
    module = load_contract_module(contract)
    problems = _validate_inputs(module, new_parties, new_inputs)
    if problems:
        raise ContractError('修改内容校验失败：' + '；'.join(problems))

    # 与末方签署时采用相同的余额基准，试算结束撤销所有字段、日志和通知。
    from copy import copy
    _posting_year(contract)
    lock_resources(contract, proposed=new_parties, rollback=True)
    candidate = copy(contract)
    candidate.inputs, candidate.parties = new_inputs, new_parties
    candidate.round_no += 1
    candidate.status = Contract.Status.PENDING_EXEC
    with comp_atomic():
        _rollback_active(contract, user)
        check_problems, check_basis = run_check_ex(
            module, candidate, basis=_contract_basis(candidate))
        transaction.set_rollback(True, using=ctx.get_competition_alias())
    mapping = {p['role']: p['companyId'] for p in new_parties}
    record_check(contract, 'MODIFY', check_problems, user=user, basis=check_basis, role_companies=mapping)  # 通过留痕
    if check_problems:
        # 失败留痕由 run_locked 在回滚后补记（同事务记录会随回滚丢失）
        exc = CheckFailedError('新的检查未通过：' + '；'.join(check_problems))
        exc.check_record = dict(contract=contract, checkpoint='MODIFY', role_companies=mapping,
                                problems=check_problems, user=user, basis=check_basis)
        raise exc

    _archive_content(contract, user, 'CONTRACT_PROPOSAL', requestId=mod.pk,
                     inputs=new_inputs, parties=new_parties)
    mod.proposed_inputs = new_inputs
    mod.proposed_parties = new_parties
    mod.submitted_at = timezone.now()
    mod.submitted_by = user.id
    mod.submitted_by_username = user.username
    mod.status = ContractModRequest.Status.SUBMITTED
    # 新一轮提交后，之前的内容审核结论不再适用
    mod.content_reviewed_by = None
    mod.content_reviewed_by_username = ''
    mod.content_reviewed_at = None
    mod.content_review_note = ''
    mod.save(update_fields=[
        'status', 'proposed_inputs', 'proposed_parties', 'submitted_at',
        'submitted_by', 'submitted_by_username', 'content_reviewed_by',
        'content_reviewed_by_username', 'content_reviewed_at', 'content_review_note',
        'updated_at',
    ])
    contract.status = Contract.Status.MOD_REVIEWING
    contract.save(update_fields=['status', 'updated_at'])
    from apps.competition.messages.services import notify_competition_super_admins
    notify_competition_super_admins(
        kind='CONTRACT_MOD_REVIEWING',
        title=f'合同 {contract.unified_number or contract.id} 修改内容待审核',
        body=f'{user.username} 已提交最终修改内容，审核通过后才会重新落账。',
        payload={'contractId': contract.id, 'modRequestId': mod.id},
    )
    return contract

def _execute_after_modify(contract: Contract):
    """修改后重新进入执行流：自动执行 → 再次检查 → 重新落账（round 保持，调用方已开事务）。"""
    _execute(contract, operator=_actor(contract),
             source=FieldLog.Source.CONTRACT_REPOST,
             recheck_error='重落账前检查未通过：')
    # 修改完成：重新落账后解冻，恢复正常手工修改
    unfreeze_contract(contract, reason='修改完成，资源解冻')
    _notify_mod_parties(contract, '修改完成，合同已重新落账',
                        f'统一编号 {contract.unified_number}（第 {contract.round_no} 轮）')

def review_backfill(contract: Contract, *, user, approve: bool, note: str = '', expected_version=None):
    """补录审核（事务内锁合同行）。"""
    return run_locked(
        contract, lambda c: _review_backfill(c, user=user, approve=approve, note=note),
        expected_version=expected_version)

def _review_backfill(contract: Contract, *, user, approve: bool, note: str = ''):
    """补录合同需超级管理员审核：通过 → DRAFT 确认链；驳回 → 取消。"""
    if contract.status != Contract.Status.BACKFILL_REVIEW:
        raise ContractError(f'当前状态 {contract.status} 不在补录审核中')
    if approve:
        contract.status = Contract.Status.DRAFT
    else:
        contract.status = Contract.Status.CANCELLED
    _archive_content(contract, user, 'CONTRACT_BACKFILL_DECISION', approve=approve, note=note)
    if not approve:
        contract.cancelled_at = timezone.now()
        contract.cancelled_by_username = user.username
        contract.cancel_reason = ('补录驳回：' + note)[:200]
    contract.save(update_fields=['status', 'updated_at', 'cancelled_at', 'cancelled_by_username', 'cancel_reason'])
    from apps.competition.messages.services import send_message
    send_message(
        contract.created_by, kind='CONTRACT_BACKFILL_REVIEW',
        title=f'补录合同 {contract.name or contract.id} 审核{"通过" if approve else "被驳回"}',
        body=f'审核人 {user.username}：{note or ("通过" if approve else "驳回")}',
        payload={'contractId': contract.id},
    )
    return contract

def _notify_pending_party(contract: Contract, parties=None):
    from apps.competition.messages.services import send_message
    parties = parties or sorted(contract.parties, key=lambda p: p.get('confirmOrder', 0))
    index = contract.pending_party_index
    if index >= len(parties):
        return
    current = parties[index]
    for uid in signing_managers(current.get('companyId')):
        send_message(
            uid, kind='CONTRACT_CONFIRM_PENDING',
            title=f'合同 {contract.name or contract.unified_number or contract.id} 等待你确认',
            body=f'参与方 {current["role"]} 请确认合同。',
            payload={'contractId': contract.id, 'partyRole': current['role']},
        )

def _notify_mod_parties(contract: Contract, title: str, body: str):
    from apps.competition.messages.services import send_message
    users = set()
    for p in contract.parties:
        users |= signing_managers(p.get('companyId'))
    users.add(contract.created_by)
    for uid in users:
        send_message(uid, kind='CONTRACT_MOD', title=title, body=body,
                     payload={'contractId': contract.id})
