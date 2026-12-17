"""补录支持：历史基准、落账后同步到当前值/当前财年、快照刷新与撤回。"""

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
from .base import (
    _assert_backfill_backup,
    _definitions_lookup,
    _notify_companies_changed,
    _upsert_field_value_row,
    party_company_map,
)
from .context import (
    _read_value,
)

def _backup_basis(contract: Contract):
    from apps.competition.fiscal.models import FiscalYearBackup
    basis = {}
    for backup in FiscalYearBackup.objects.filter(fiscal_year_id=contract.fiscal_year_id):
        basis[backup.company_id] = backup.snapshot or {}
    return basis

def _contract_basis(contract: Contract):
    """补录合同的历史基准（所补录财年末快照）；非补录返回 None。

    同一财年可能有多张已落账补录：快照是财年末原始状态，需按时间顺序重放这些补录效果，
    得到「截至当前」的有效历史基准（否则会重复使用同一份产能）。
    """
    if not (contract.is_backfill and contract.fiscal_year_id):
        return None
    _assert_backfill_backup(contract)
    basis = _backup_basis(contract)
    from django.db.models import F
    prior = (
        ContractFieldEffect.objects
        .filter(
            contract__is_backfill=True,
            contract__fiscal_year_id=contract.fiscal_year_id,
            contract__deleted_at__isnull=True,
            contract__status__in=[
                Contract.Status.POSTED,
                Contract.Status.MOD_APPLYING,
                Contract.Status.MOD_EDITING,
                Contract.Status.MOD_REVIEWING,
            ],
            round_no=F('contract__round_no'),
            region__isnull=True,
        )
        .exclude(contract_id=contract.id)
        .order_by('contract__posted_at', 'contract__id', 'id')
    )
    for effect in prior:
        snap = basis.setdefault(effect.company_id, {})
        current = snap.get(effect.field_key, 0)
        snap[effect.field_key] = effect_after(current, effect.op, effect.value_raw)
    return basis

def _backfill_sync_bases(contract: Contract, effects) -> dict:
    """补录落账前读取「当前数据」基准：优先无财年行，否则取落账前最新财年值。"""
    companies = party_company_map(contract)
    definition_for = _definitions_lookup()

    bases = {}
    for effect in effects:
        if getattr(effect, 'region', ''):
            continue
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        if (definition is None or definition.timer_enabled
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        key = (company.id, effect.field)
        if key in bases:
            continue
        row = CompanyFieldValue.objects.filter(
            company=company, field_key=effect.field, fiscal_year__isnull=True,
        ).first()
        bases[key] = row.value if row is not None else _read_value(
            company, effect.field, None)
    return bases

def _backfill_sync(contract: Contract, effects, operator, *, bases=None):
    """补录落账后：非财年定时器字段同步到当前数据（BACKFILL_SYNC）；财年定时器字段不向后同步。"""
    companies = party_company_map(contract)
    definition_for = _definitions_lookup()

    state = dict(bases or {})
    for effect in effects:
        if getattr(effect, 'region', ''):
            continue  # 区域字段不参与财年定时器同步（只影响区域自身的值）
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        if (not definition or definition.timer_enabled
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        key = (company.id, effect.field)
        current = (
            state[key] if key in state
            else _read_value(company, effect.field, None)
        )
        after = effect_after(current, effect.op, effect.value)
        _write_base_value(company, effect.field, after)
        state[key] = after
        write_field_log(
            company=company, field_key=effect.field, op=effect.op,
            before=current, after=after, source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, round_no=contract.round_no, operator=operator,
        )

def _backfill_region_effects(contract, effects):
    """补录中需要同步到当前财年的区域字段效果（公式字段不可由合同修改）。"""
    from apps.competition.contracts.region_effects import resolve_region
    from apps.competition.regions.models import RegionField

    out = []
    for effect in effects:
        raw_region = getattr(effect, 'region', '')
        if not raw_region:
            continue
        region = resolve_region(raw_region)
        field = RegionField.objects.filter(field_key=effect.field).first()
        if field is None or (field.formula or '').strip():
            continue
        out.append((effect, region, field))
    return out

def _backfill_region_sync_bases(contract, effects) -> dict:
    """补录落账前当前财年区域值基准（用于同步到当前财年）。"""
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.regions.services import read_region_value

    current_year = current_open_fiscal_year()
    if current_year is None:
        return {}
    if contract.fiscal_year_id and contract.fiscal_year_id == current_year.id:
        return {}
    bases = {}
    for effect, region, field in _backfill_region_effects(contract, effects):
        key = (region.id, field.field_key)
        if key in bases:
            continue
        bases[key] = read_region_value(
            region.id, field.field_key, field.default_value,
            fiscal_year=current_year,
        )
    return bases

def _backfill_region_sync(contract, effects, operator, *, bases=None) -> int:
    """补录落账后把区域字段效果同步到当前进行中财年。"""
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.regions.services import (
        _write_region_value_raw, recompute_region_formulas, read_region_value,
    )

    current_year = current_open_fiscal_year()
    if current_year is None:
        return 0
    if contract.fiscal_year_id and contract.fiscal_year_id == current_year.id:
        return 0
    companies = party_company_map(contract)
    state = dict(bases or {})
    touched_regions = set()
    synced = 0
    for effect, region, field in _backfill_region_effects(contract, effects):
        company = resolve_effect_company(effect, companies)
        key = (region.id, field.field_key)
        current = (
            state[key] if key in state else read_region_value(
                region.id, field.field_key, field.default_value,
                fiscal_year=current_year)
        )
        after = effect_after(current, effect.op, effect.value)
        _write_region_value_raw(
            region.id, field.field_key, after, fiscal_year=current_year)
        state[key] = after
        touched_regions.add(region.id)
        synced += 1
        write_field_log(
            company=company, region=region, field_key=field.field_key,
            op=effect.op, before=current, after=after,
            source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, round_no=contract.round_no, operator=operator,
            fiscal_year=current_year,
        )
    for region_id in touched_regions:
        recompute_region_formulas(region_id, fiscal_year=current_year)
    return synced

def _refresh_backfill_snapshots(contract: Contract, *, round_no=None,
                                changed_fields=None):
    """补录执行/回滚后，刷新所补录财年 CLOSE 快照中的受影响字段与重算公式字段。"""
    if not (contract.is_backfill and contract.fiscal_year_id):
        return 0
    from apps.competition.fiscal.models import FiscalFieldSnapshot
    from apps.competition.fiscal.services import refresh_field_snapshot_values

    target_round = contract.round_no if round_no is None else round_no
    effects = ContractFieldEffect.objects.filter(
        contract=contract, round_no=target_round)
    company_fields = {
        (effect.company_id, effect.field_key)
        for effect in effects if effect.region_id is None
    }
    region_fields = {
        (effect.region_id, effect.field_key)
        for effect in effects if effect.region_id is not None
    }
    if changed_fields:
        for company_id, keys in changed_fields.items():
            for field_key in keys:
                company_fields.add((int(company_id), str(field_key)))
    if region_fields:
        from apps.competition.regions.models import RegionField

        region_ids = {region_id for region_id, _ in region_fields}
        formula_keys = set(
            RegionField.objects.exclude(formula='')
            .values_list('field_key', flat=True))
        region_fields.update(
            (region_id, field_key)
            for region_id in region_ids for field_key in formula_keys
        )
    if not company_fields and not region_fields:
        return 0
    return refresh_field_snapshot_values(
        contract.fiscal_year,
        company_fields=company_fields,
        region_fields=region_fields,
        stage=FiscalFieldSnapshot.Stage.CLOSE,
    )

def _rollback_backfill_region_sync(contract: Contract, *, operator, target_round):
    """撤回补录同步到当前财年的区域字段值（按 BACKFILL_SYNC 日志逐条逆运算）。"""
    from apps.competition.regions.models import RegionField, RegionFieldValue
    from apps.competition.regions.services import (
        _write_region_value_raw, current_region_fiscal_year,
        recompute_region_formulas,
    )

    effects = list(
        contract.effects.filter(round_no=target_round, region__isnull=False)
        .order_by('created_at', 'id'))
    definitions = {
        field.field_key: field
        for field in RegionField.objects.filter(
            field_key__in={effect.field_key for effect in effects})
    }
    eligible = [
        effect for effect in effects
        if definitions.get(effect.field_key) is not None
        and not (definitions[effect.field_key].formula or '').strip()
    ]
    logs = list(
        FieldLog.objects.filter(
            contract=contract, round_no=target_round,
            source=FieldLog.Source.BACKFILL_SYNC, region__isnull=False,
        ).order_by('id')
    )
    pairs = []
    if len(eligible) == len(logs):
        for effect, log in zip(eligible, logs):
            if (log.region_id == effect.region_id
                    and log.field_key == effect.field_key):
                pairs.append((effect, log))
    if len(pairs) != len(eligible) or not eligible:
        return 0

    reverted = 0
    touched = set()
    for effect, log in reversed(pairs):
        fiscal_year = log.fiscal_year or current_region_fiscal_year()
        row = RegionFieldValue.objects.filter(
            region_id=effect.region_id, field_key=effect.field_key,
            fiscal_year=fiscal_year).first()
        if row is None:
            continue
        current = row.value
        after, inverse_op = ops.inverse_apply(
            current, effect.op, effect.value_raw, log.before_raw, log.after_raw)
        _write_region_value_raw(
            effect.region_id, effect.field_key, after, fiscal_year=fiscal_year)
        write_field_log(
            company=effect.company, region=effect.region,
            field_key=effect.field_key, op=inverse_op,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
            fiscal_year=fiscal_year,
        )
        touched.add((effect.region_id, fiscal_year))
        reverted += 1
    for region_id, fiscal_year in touched:
        recompute_region_formulas(region_id, fiscal_year=fiscal_year)
    if reverted:
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'backfill_sync'})
    return reverted

def rollback_backfill_sync(contract: Contract, *, operator, round_no=None):
    """撤回补录合同同步到「当前值」的部分（BACKFILL_SYNC 不是 effect，回滚轮次带不走它）。"""
    if not (contract.is_backfill and contract.fiscal_year_id):
        return 0
    from apps.competition.fieldlogs.models import FieldLog
    target_round = contract.round_no if round_no is None else round_no
    region_reverted = _rollback_backfill_region_sync(
        contract, operator=operator, target_round=target_round)
    effects = list(
        contract.effects.filter(round_no=target_round, region__isnull=True)
        .order_by('created_at', 'id'))
    definition_for = _definitions_lookup()

    eligible = []
    for effect in effects:
        definition = definition_for(effect.company, effect.field_key)
        if (definition is not None and not definition.timer_enabled
                and definition.data_table == IndustryField.DataTable.FINANCE):
            eligible.append(effect)
    sync_logs = list(
        FieldLog.objects.filter(
            contract=contract, round_no=target_round,
            source=FieldLog.Source.BACKFILL_SYNC,
            region__isnull=True,
        ).order_by('id')
    )
    pairs = []
    if len(eligible) == len(sync_logs):
        for effect, log in zip(eligible, sync_logs):
            if (log.company_id == effect.company_id
                    and log.field_key == effect.field_key):
                pairs.append((effect, log))

    reverted = 0
    if len(pairs) == len(eligible) and eligible:
        # 新契约：按 BACKFILL_SYNC 审计里记录的无财年前后值逆运算（处理 SET/容器更准确）
        for effect, log in reversed(pairs):
            row = CompanyFieldValue.objects.filter(
                company_id=effect.company_id, field_key=effect.field_key,
                fiscal_year__isnull=True,
            ).first()
            if row is None:
                continue
            company = effect.company
            current = row.value
            after, inverse_op = ops.inverse_apply(
                current, effect.op, effect.value_raw,
                log.before_raw, log.after_raw)
            _write_base_value(company, effect.field_key, after)
            write_field_log(
                company=company, field_key=effect.field_key, op=inverse_op,
                before=current, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
                contract=contract, round_no=target_round, operator=operator,
            )
            reverted += 1
        if reverted:
            _notify_companies_changed(ctx.get_competition_id(), reason='backfill_sync')
        return reverted + region_reverted

    # 兼容改动前没有 BACKFILL_SYNC 日志的历史合同
    for effect in reversed(effects):
        if effect.region_id:
            continue
        definition = definition_for(effect.company, effect.field_key)
        if (definition is None or definition.timer_enabled
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        company = effect.company
        current = _read_value(company, effect.field_key, None)
        after, inverse_op = ops.inverse_apply(
            current, effect.op, effect.value_raw, effect.before_raw,
            effect.after_raw)
        _write_base_value(company, effect.field_key, after)
        write_field_log(
            company=company, field_key=effect.field_key, op=inverse_op,
            before=current, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
        )
        reverted += 1
    if reverted:
        _notify_companies_changed(ctx.get_competition_id(), reason='backfill_sync')
    return reverted + region_reverted

def _write_base_value(company, field_key, value):
    """写「当前数据」行（无财年行）——补录同步的落点。"""
    return _upsert_field_value_row(company, field_key, None, value)
