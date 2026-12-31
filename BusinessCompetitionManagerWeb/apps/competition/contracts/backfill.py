"""补录支持：历史基准、落账后同步到当前值/当前财年、快照刷新与撤回。"""

from django.conf import settings
from django.db import transaction
from django.utils import timezone
import copy
import json
import math
import logging
from apps.common import context as ctx
from apps.competition.contracts.audit import write_field_log
from apps.competition.contracts.errors import (
    CheckFailedError, ContractError, ContractPermissionError,
)
from apps.competition.contracts.models import (
    Contract, ContractBackfillSync, ContractConfirmation, ContractFieldEffect,
    ContractModRequest, ContractRollback, NumberSequence,
)
from apps.competition.contracts.region_effects import apply_region_effect
from apps.competition.contracts.values import (
    effect_after, ensure_numeric_effect, resolve_effect_company,
)
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fieldlogs.models import FieldChange
from apps.competition.fieldlogs.services import (
    record_field_change, revert_change_value,
)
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


def _aligned_effect_rows(contract, effects, effect_rows):
    if effect_rows is not None:
        return list(effect_rows)
    rows = list(
        contract.effects.filter(round_no=contract.round_no)
        .order_by('created_at', 'id')
    )
    if len(rows) == len(effects):
        return rows
    return [None] * len(effects)


def _backup_basis(contract: Contract):
    from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYearBackup

    year = contract.fiscal_year_id
    basis = {b.company_id: b.snapshot or {} for b in FiscalYearBackup.objects.filter(fiscal_year_id=year)}
    # 旧版备份可能把建档值当作结转值。仅对本年未写入过的财务行读取期末快照。
    # 首次补录写入后快照会改变，此后必须从首笔补录的原始基准重放。
    parties = {p['companyId'] for p in contract.parties} & basis.keys()
    existing = set(CompanyFieldValue.objects.filter(
        fiscal_year_id=year, company_id__in=parties).values_list('company_id', 'field_key'))
    closes = FiscalFieldSnapshot.objects.filter(
        fiscal_year_id=year, stage='CLOSE', scope='COMPANY', company_id__in=parties)
    companies = {c.pk: c for c in party_company_map(contract).values()}
    definition_for = _definitions_lookup()
    for cid, key, value in closes.values_list('company_id', 'field_key', 'value'):
        if (cid, key) in existing or cid not in companies or key not in basis[cid] or value == basis[cid][key]:
            continue
        definition = definition_for(companies[cid], key)
        if definition and definition.data_table == IndustryField.DataTable.FINANCE:
            basis[cid][key] = value
    first = ContractFieldEffect.objects.filter(
        contract__is_backfill=True, contract__fiscal_year_id=year, company_id__in=parties,
        region_id=None).order_by('company_id', 'field_key', 'pk').distinct('company_id', 'field_key')
    for effect in first:
        if (effect.definition_snapshot or {}).get('data_table') == 'FINANCE':
            basis[effect.company_id][effect.field_key] = effect.before_raw
    return basis

def _contract_basis(contract: Contract, *, include_current=False):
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
                Contract.Status.MOD_SIGNING,
                Contract.Status.TERM_REVIEW,
            ],
            round_no=F('contract__round_no'),
            region__isnull=True,
        )
        .order_by('contract__posted_at', 'contract__id', 'id')
    )
    if not include_current:
        prior = prior.exclude(contract_id=contract.id)
    for effect in prior:
        snap = basis.setdefault(effect.company_id, {})
        current = snap.get(effect.field_key, 0)
        snap[effect.field_key] = effect_after(current, effect.op, effect.value_raw)
    return basis

def _backfill_sync_bases(contract: Contract, effects) -> dict:
    """补录落账前读取「当前数据」基准：优先开放财年，无开放财年时保留无财年口径。"""
    from apps.competition.fiscal.services import current_open_fiscal_year
    target = current_open_fiscal_year()
    companies = party_company_map(contract)
    definition_for = _definitions_lookup()

    bases = {}
    for effect in effects:
        if getattr(effect, 'region', ''):
            continue
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        if (definition is None or definition.timer_enabled or definition.formula
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        key = (company.id, effect.field)
        if key in bases:
            continue
        row = CompanyFieldValue.objects.filter(
            company=company, field_key=effect.field, fiscal_year=target,
        ).first()
        bases[key] = row.value if row is not None else _read_value(
            company, effect.field, target)
    return bases

def _backfill_sync(contract: Contract, effects, operator, *, bases=None,
                   effect_rows=None):
    """补录落账后：非财年定时器字段同步到当前数据（BACKFILL_SYNC）；财年定时器字段不向后同步。"""
    companies = party_company_map(contract)
    rows = _aligned_effect_rows(contract, effects, effect_rows)

    from apps.competition.fiscal.services import current_open_fiscal_year
    target = current_open_fiscal_year()
    touched = {}
    state = dict(bases or {})
    for index, effect in enumerate(effects):
        if getattr(effect, 'region', ''):
            continue  # 区域字段不参与财年定时器同步（只影响区域自身的值）
        effect_row = rows[index] if index < len(rows) else None
        if effect_row is None or not effect_row.backfill_sync_expected:
            continue
        company = resolve_effect_company(effect, companies)
        key = (company.id, effect.field)
        current = (
            state[key] if key in state
            else _read_value(company, effect.field, target)
        )
        op, value = effect.op, effect.value
        if target:
            if target.pk == contract.fiscal_year_id:
                raise ContractError('补录财年不能与当前财年相同')
            # 定值等操作只把历史差额带到当前财年，保留本年独立变化。
            if all(type(v) in (int, float) for v in (current, effect_row.before_raw, effect_row.after_raw)):
                op, value = ops.ADD, effect_row.after_raw - effect_row.before_raw
            elif op == ops.SET and current != effect_row.before_raw:
                raise ContractError('当前财年非数值字段已变化，无法安全同步补录定值')
            touched[company.pk] = company
        after = effect_after(current, op, value)
        _upsert_field_value_row(company, effect.field, target, after)
        state[key] = after
        ContractBackfillSync.objects.create(
            contract=contract, effect=effect_row, fiscal_year=target,
            before_raw=current, after_raw=after,
        )
        record_field_change(
            target=FieldChange.Target.COMPANY,
            company=company, field_key=effect.field, fiscal_year=target,
            op=op, value=value, before=current, after=after,
            source=FieldLog.Source.BACKFILL_SYNC, contract=contract,
            effect=effect_row, round_no=contract.round_no,
            role=FieldChange.Role.BACKFILL_SYNC, operator=operator,
        )
        write_field_log(
            company=company, field_key=effect.field, op=op, fiscal_year=target,
            before=current, after=after, source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, round_no=contract.round_no, operator=operator,
        )
    for company in touched.values():
        from apps.competition.industries.services import recompute_company_fields
        recompute_company_fields(company, fiscal_year=target, operator=operator,
                                 log_source=FieldLog.Source.BACKFILL_SYNC)
    if contract.is_backfill and not contract.backfill_sync_tracked:
        contract.backfill_sync_tracked = True
        contract.save(update_fields=['backfill_sync_tracked'])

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

def _backfill_region_sync(contract, effects, operator, *, bases=None,
                          effect_rows=None) -> int:
    """补录落账后把区域字段效果同步到当前进行中财年。"""
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.regions.services import (
        _write_region_value_raw, lock_region_value,
        recompute_region_formulas,
    )

    current_year = current_open_fiscal_year()
    if current_year is None:
        return 0
    if contract.fiscal_year_id and contract.fiscal_year_id == current_year.id:
        return 0
    companies = party_company_map(contract)
    rows = _aligned_effect_rows(contract, effects, effect_rows)
    state = dict(bases or {})
    touched_regions = set()
    synced = 0
    for index, effect in enumerate(effects):
        if not getattr(effect, 'region', ''):
            continue
        effect_row = rows[index] if index < len(rows) else None
        if effect_row is None or not effect_row.backfill_sync_expected:
            continue
        region = effect_row.region
        if region is None:
            continue
        field_key = effect.field or effect_row.field_key
        default = (effect_row.definition_snapshot or {}).get('default_value')
        company = resolve_effect_company(effect, companies)
        key = (region.id, field_key)
        _locked_fy, value_row = lock_region_value(
            region.id, field_key, default, fiscal_year=current_year)
        current = state[key] if key in state else value_row.value
        after = effect_after(current, effect.op, effect.value)
        _write_region_value_raw(
            region.id, field_key, after, fiscal_year=current_year)
        state[key] = after
        ContractBackfillSync.objects.create(
            contract=contract, effect=effect_row, fiscal_year=current_year,
            before_raw=current, after_raw=after,
        )
        record_field_change(
            target=FieldChange.Target.REGION,
            company=company, region=region, field_key=field_key,
            fiscal_year=current_year, op=effect.op, value=effect.value,
            before=current, after=after,
            source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, effect=effect_row,
            round_no=contract.round_no,
            role=FieldChange.Role.BACKFILL_SYNC, operator=operator,
        )
        touched_regions.add(region.id)
        synced += 1
        write_field_log(
            company=company, region=region, field_key=field_key,
            op=effect.op, before=current, after=after,
            source=FieldLog.Source.BACKFILL_SYNC,
            contract=contract, round_no=contract.round_no, operator=operator,
            fiscal_year=current_year,
        )
    for region_id in touched_regions:
        recompute_region_formulas(region_id, fiscal_year=current_year)
    if contract.is_backfill and not contract.backfill_sync_tracked:
        contract.backfill_sync_tracked = True
        contract.save(update_fields=['backfill_sync_tracked'])
    return synced

def _snapshot_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _shift_snapshot_value(value, before, after):
    """按目标快照的增量平移当前 OPEN 快照，保留下一年自身已发生的变动。"""
    if _snapshot_number(value) and _snapshot_number(before) and _snapshot_number(after):
        return value + (after - before)
    if isinstance(value, dict) and isinstance(before, dict) and isinstance(after, dict):
        result = dict(value)
        changed = False
        for key in set(before) | set(after):
            old = before.get(key, 0)
            new = after.get(key, 0)
            if not (_snapshot_number(old) and _snapshot_number(new)):
                continue
            delta = new - old
            current = result.get(key, 0)
            if delta and _snapshot_number(current):
                result[key] = current + delta
                changed = True
        return result if changed else value
    if value == before:
        return copy.deepcopy(after)
    return value


def _refresh_backfill_snapshots(contract: Contract, *, round_no=None,
                                changed_fields=None, update_backup=False, historical_formulas=None):
    """刷新目标财年 CLOSE 快照；普通合同回滚时同步刷新备份与当前财年 OPEN 基准。"""
    if not contract.fiscal_year_id:
        return 0
    from apps.competition.fiscal.models import FiscalFieldSnapshot
    from apps.competition.fiscal.services import (
        current_open_fiscal_year, notify_field_snapshots_changed,
        refresh_field_snapshot_values, refresh_fiscal_year_backup_values,
    )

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
    data_table_overrides = {
        (effect.company_id, effect.field_key): effect.definition_snapshot.get('data_table')
        for effect in effects
        if effect.region_id is None
        and isinstance(effect.definition_snapshot, dict)
        and effect.definition_snapshot.get('data_table')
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
    current_fy = None
    if update_backup or contract.is_backfill:
        candidate = current_open_fiscal_year()
        if candidate is not None and contract.fiscal_year.year < candidate.year:
            current_fy = candidate

    def _snapshot_rows(fy, stage):
        company_rows = {}
        region_rows = {}
        if company_fields and fy is not None:
            company_ids = {company_id for company_id, _ in company_fields}
            keys = {field_key for _, field_key in company_fields}
            for row in FiscalFieldSnapshot.objects.filter(
                    fiscal_year=fy, stage=stage,
                    scope=FiscalFieldSnapshot.Scope.COMPANY,
                    company_id__in=company_ids, field_key__in=keys):
                company_rows[(row.company_id, row.field_key)] = row
        if region_fields and fy is not None:
            region_ids = {region_id for region_id, _ in region_fields}
            keys = {field_key for _, field_key in region_fields}
            for row in FiscalFieldSnapshot.objects.filter(
                    fiscal_year=fy, stage=stage,
                    scope=FiscalFieldSnapshot.Scope.REGION,
                    region_id__in=region_ids, field_key__in=keys):
                region_rows[(row.region_id, row.field_key)] = row
        return company_rows, region_rows

    # 定时器的期初值有独立来源，历史更正不能覆盖当年重置。
    reset_company = set()
    reset_region = set()
    if current_fy and contract.is_backfill:
        for effect in effects:
            if (effect.definition_snapshot or {}).get('timer_enabled'):
                if effect.region_id:
                    reset_region.add((effect.region_id, effect.field_key))
                else:
                    reset_company.add((effect.company_id, effect.field_key))

    before_close_company, before_close_region = _snapshot_rows(
        contract.fiscal_year, FiscalFieldSnapshot.Stage.CLOSE) if current_fy else ({}, {})
    before_open_company, before_open_region = _snapshot_rows(
        current_fy, FiscalFieldSnapshot.Stage.OPEN) if current_fy else ({}, {})

    historical = dict(historical_formulas or {})
    if contract.is_backfill:
        entity_keys = {key for key, table in data_table_overrides.items() if table == 'ENTITY'}
        if entity_keys and FiscalFieldSnapshot.objects.filter(
                fiscal_year=contract.fiscal_year, stage=FiscalFieldSnapshot.Stage.CLOSE,
                company_id__in={key[0] for key in entity_keys}).exists():
            basis = _contract_basis(contract)
            for cid, key in entity_keys:
                historical[cid, key] = basis.get(cid, {}).get(key, 0)
            if round_no is None:  # 新落账。回滚时只保留其他有效合同。
                for effect in effects.order_by('pk'):
                    key = (effect.company_id, effect.field_key)
                    if not effect.region_id and key in historical:
                        historical[key] = effect_after(historical[key], effect.op, effect.value_raw)

    refreshed = refresh_field_snapshot_values(
        contract.fiscal_year,
        company_fields=company_fields,
        region_fields=region_fields,
        stage=FiscalFieldSnapshot.Stage.CLOSE,
        data_table_overrides=data_table_overrides, company_overrides=historical,
    )
    if update_backup and company_fields:
        refresh_fiscal_year_backup_values(
            contract.fiscal_year, company_fields=company_fields)
    if current_fy is not None:
        # 回溯修改已结束财年后，按目标快照的增量平移当前进行中财年的
        # OPEN 快照，保留下一年自身已发生的变动。
        after_close_company, after_close_region = _snapshot_rows(
            contract.fiscal_year, FiscalFieldSnapshot.Stage.CLOSE)
        changed = []
        for open_map, before_close_map, after_close_map, reset in (
            (before_open_company, before_close_company, after_close_company, reset_company),
            (before_open_region, before_close_region, after_close_region, reset_region),
        ):
            for key, open_row in open_map.items():
                if key in reset:
                    continue
                before_row = before_close_map.get(key)
                after_row = after_close_map.get(key)
                if before_row is None or after_row is None:
                    continue
                value = _shift_snapshot_value(
                    open_row.value, before_row.value, after_row.value)
                if value != open_row.value:
                    open_row.value = value
                    changed.append(open_row)
        if changed:
            FiscalFieldSnapshot.objects.bulk_update(changed, ['value'])
            notify_field_snapshots_changed()
            refreshed += len(changed)
    return refreshed


def _tracked_sync_records(contract, target_round):
    effects = list(contract.effects.filter(round_no=target_round))
    records = list(
        ContractBackfillSync.objects.filter(
            contract=contract, effect__round_no=target_round,
        ).select_related('effect', 'effect__company', 'effect__region', 'fiscal_year')
        .order_by('id')
    )
    expected = {effect.id for effect in effects if effect.backfill_sync_expected}
    actual = {record.effect_id for record in records}
    if expected != actual:
        raise ContractError(
            f'补录同步记录不完整：应同步 {len(expected)} 条，'
            f'实际 {len(actual)} 条，无法安全回滚')
    from apps.competition.fiscal.models import FiscalYear
    for record in records:
        if not record.fiscal_year_id and FiscalYear.objects.filter(opened_at__gte=record.created_at).exists():
            raise ContractError('无财年补录已跨期，请先核对跨年结转')
        if (record.contract_id != contract.id
                or record.effect.contract_id != contract.id):
            raise ContractError('补录同步记录与合同不匹配，无法安全回滚')
        if not FieldChange.objects.filter(
                effect_id=record.effect_id,
                role=FieldChange.Role.BACKFILL_SYNC).exists():
            raise ContractError('补录同步记录缺少字段变更链，无法安全回滚')
        if record.effect.region_id is not None and record.fiscal_year_id is None:
            raise ContractError('区域补录同步记录缺少目标财年，无法安全回滚')
        if record.fiscal_year_id is not None:
            if record.fiscal_year.status != 'OPEN' or record.fiscal_year_id == contract.fiscal_year_id:
                raise ContractError('原同步财年已关闭或记录异常，请先核对跨年结转')
    return records


def _rollback_tracked_sync(contract, records, operator, target_round):
    from .effects import _legacy_changes_for, _lock_company_field_rows
    from apps.competition.regions.models import RegionFieldValue
    from apps.competition.regions.services import (
        _write_region_value_raw, lock_region_value, recompute_region_formulas,
    )

    definition_for = _definitions_lookup()
    primaries = {}
    excluded_ids = set()
    for record in records:
        primary = FieldChange.objects.filter(
            effect_id=record.effect_id,
            role=FieldChange.Role.BACKFILL_SYNC,
        ).order_by('id').first()
        if primary is None:
            raise ContractError('补录同步记录缺少字段变更链，无法安全回滚')
        if (primary.fiscal_year_id != record.fiscal_year_id or
                primary.field_key != record.effect.field_key or
                primary.company_id != record.effect.company_id or
                primary.region_id != record.effect.region_id or
                primary.before_raw != record.before_raw or primary.after_raw != record.after_raw):
            raise ContractError('补录同步流水与目标记录不一致，无法安全回滚')
        primaries[record.id] = primary
        excluded_ids.add(primary.id)

    for record in records:
        effect = record.effect
        if effect.region_id is not None:
            if (record.fiscal_year_id is None or effect.region is None
                    or not RegionFieldValue.objects.filter(
                        region_id=effect.region_id,
                        field_key=effect.field_key,
                        fiscal_year_id=record.fiscal_year_id,
                    ).exists()):
                raise ContractError(
                    '区域补录同步记录对应的值行不存在，无法安全回滚')
        elif not CompanyFieldValue.objects.filter(
                company_id=effect.company_id, field_key=effect.field_key,
                fiscal_year_id=record.fiscal_year_id).exists():
            raise ContractError(
                '补录同步记录对应的当前值行不存在，无法安全回滚')

    company_ids = {
        record.effect.company_id for record in records
        if record.effect.region_id is None
    }
    if company_ids:
        _lock_company_field_rows(company_ids)

    touched_regions = set()
    region_reverted = 0
    for record in reversed([
            item for item in records if item.effect.region_id is not None]):
        effect = record.effect
        region = effect.region
        if region is None or record.fiscal_year is None:
            raise ContractError('区域补录同步记录缺少区域或目标财年，无法安全回滚')
        primary = primaries[record.id]
        default = (effect.definition_snapshot or {}).get('default_value')
        locked_fy, row = lock_region_value(
            region.id, effect.field_key, default,
            fiscal_year=record.fiscal_year,
        )
        current = row.value
        after, inverse_op, _used_chain = revert_change_value(
            primary, current, exclude_ids=excluded_ids,
            legacy=_legacy_changes_for(primary, definition_for).values())
        _write_region_value_raw(
            region.id, effect.field_key, after, fiscal_year=locked_fy)
        rollback_change = record_field_change(
            target=FieldChange.Target.REGION,
            company=effect.company, region=region, field_key=effect.field_key,
            fiscal_year=locked_fy, op=ops.SET, value=after,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, effect=effect, round_no=target_round,
            role=FieldChange.Role.ROLLBACK, operator=operator,
        )
        excluded_ids.add(rollback_change.id)
        write_field_log(
            company=effect.company, region=region,
            field_key=effect.field_key, op=inverse_op,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
            fiscal_year=locked_fy,
        )
        touched_regions.add((region.id, locked_fy))
        region_reverted += 1
    for region_id, fiscal_year in touched_regions:
        recompute_region_formulas(region_id, fiscal_year=fiscal_year)

    company_reverted = 0
    touched_companies = {}
    for record in reversed([
            item for item in records if item.effect.region_id is None]):
        effect = record.effect
        company = effect.company
        primary = primaries[record.id]
        row = CompanyFieldValue.objects.filter(
            company_id=effect.company_id, field_key=effect.field_key,
            fiscal_year_id=record.fiscal_year_id,
        ).first()
        if row is None:
            raise ContractError('补录同步记录对应的当前值行不存在，无法安全回滚')
        current = row.value
        after, inverse_op, _used_chain = revert_change_value(
            primary, current, exclude_ids=excluded_ids,
            legacy=_legacy_changes_for(primary, definition_for).values())
        _upsert_field_value_row(company, effect.field_key, record.fiscal_year, after)
        if record.fiscal_year_id:
            touched_companies[company.pk] = (company, record.fiscal_year)
        rollback_change = record_field_change(
            target=FieldChange.Target.COMPANY,
            company=company, field_key=effect.field_key, fiscal_year=record.fiscal_year,
            op=ops.SET, value=after, before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, effect=effect, round_no=target_round,
            role=FieldChange.Role.ROLLBACK, operator=operator,
        )
        excluded_ids.add(rollback_change.id)
        write_field_log(
            company=company, field_key=effect.field_key, op=inverse_op, fiscal_year=record.fiscal_year,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
        )
        company_reverted += 1
    for company, year in touched_companies.values():
        from apps.competition.industries.services import recompute_company_fields
        recompute_company_fields(company, fiscal_year=year, operator=operator,
                                 log_source=FieldLog.Source.CONTRACT_ROLLBACK)
    if company_reverted:
        _notify_companies_changed(
            ctx.get_competition_id(), reason='backfill_sync')
    if region_reverted:
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'backfill_sync'})
    return company_reverted + region_reverted


def _rollback_backfill_region_sync(contract: Contract, *, operator, target_round):
    """撤回补录同步到当前财年的区域字段值（按 BACKFILL_SYNC 日志逐条逆运算）。"""
    from apps.competition.regions.models import RegionField, RegionFieldValue
    from apps.competition.regions.services import (
        _write_region_value_raw,
        lock_region_value, recompute_region_formulas,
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
        fiscal_year = log.fiscal_year
        if not fiscal_year or fiscal_year.status != 'OPEN' or fiscal_year.pk == contract.fiscal_year_id:
            raise ContractError('原同步财年已关闭或记录异常，请先核对跨年结转')
        locked_fy, row = lock_region_value(
            effect.region_id, effect.field_key, None,
            fiscal_year=fiscal_year)
        fiscal_year = locked_fy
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
    if ContractRollback.objects.filter(
            contract=contract, round_no=target_round,
            scope=ContractRollback.Scope.BACKFILL_SYNC).exists():
        raise ContractError('该轮次补录同步已回滚，不能重复回滚')

    has_sync_records = ContractBackfillSync.objects.filter(
        contract=contract, effect__round_no=target_round).exists()
    if contract.backfill_sync_tracked or has_sync_records:
        records = _tracked_sync_records(contract, target_round)
        if not records:
            return 0
        reverted = _rollback_tracked_sync(
            contract, records, operator, target_round)
        ContractRollback.objects.create(
            contract=contract, round_no=target_round,
            scope=ContractRollback.Scope.BACKFILL_SYNC,
            operator_id=getattr(operator, 'id', None),
            operator_username=getattr(operator, 'username', ''),
        )
        return reverted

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
        if reverted or region_reverted:
            ContractRollback.objects.create(
                contract=contract, round_no=target_round,
                scope=ContractRollback.Scope.BACKFILL_SYNC,
                operator_id=getattr(operator, 'id', None),
                operator_username=getattr(operator, 'username', ''),
            )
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
    if reverted or region_reverted:
        ContractRollback.objects.create(
            contract=contract, round_no=target_round,
            scope=ContractRollback.Scope.BACKFILL_SYNC,
            operator_id=getattr(operator, 'id', None),
            operator_username=getattr(operator, 'username', ''),
        )
    return reverted + region_reverted

def _write_base_value(company, field_key, value):
    """写「当前数据」行（无财年行）——补录同步的落点。"""
    return _upsert_field_value_row(company, field_key, None, value)
