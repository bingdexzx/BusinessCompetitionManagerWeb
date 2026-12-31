"""合同效果落账与回滚：写字段值、行锁、按轮次应用效果与逆运算回滚。"""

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
    Contract, ContractConfirmation, ContractFieldEffect,
    ContractModRequest, ContractRollback, NumberSequence,
)
from apps.competition.contracts.region_effects import apply_region_effect
from apps.competition.contracts.values import (
    effect_after, ensure_numeric_effect, resolve_effect_company,
)
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fieldlogs.models import FieldChange
from apps.competition.fieldlogs.services import (
    legacy_change, record_field_change, revert_change_value,
)
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from plugins_runtime import ops
from .base import (
    _definitions_lookup,
    _notify_companies_changed,
    _upsert_field_value_row,
    company_definition_snapshot,
    party_company_map,
    recompute_contract_companies,
)
from .freeze import assert_available, ALL_FIELDS
from .context import (
    _basis_value,
    _read_value,
)
from .backfill import (
    _refresh_backfill_snapshots,
)

def _resolve_target_fy(company, field_key, fiscal_year, data_table):
    if data_table == IndustryField.DataTable.FINANCE:
        if fiscal_year is not None:
            return fiscal_year
        latest = (
            CompanyFieldValue.objects
            .filter(company=company, field_key=field_key, fiscal_year__isnull=False)
            .order_by('-fiscal_year__year')
            .first()
        )
        return latest.fiscal_year if latest else None
    return None


def _write_value(company, field_key, value, fiscal_year, *, data_table=None):
    """写字段值：财报写财年行、实体信息表写无财年行（version+1 供前端 CAS）；fiscal_year=None 时财报取最新财年行。"""
    if data_table is None:
        from apps.competition.industries.services import company_industry_field_map

        definition = company_industry_field_map(
            company, IndustryField.objects.filter(field_key=field_key)
        ).get(field_key)
        data_table = (
            definition.data_table if definition
            else IndustryField.DataTable.ENTITY
        )
    target_fy = _resolve_target_fy(company, field_key, fiscal_year, data_table)
    return _upsert_field_value_row(company, field_key, target_fy, value)

def _lock_company_field_rows(company_ids):
    """锁住涉及公司已存在的字段行（select_for_update），串行化并发落账/回滚的读-改-写。

    仅在比赛库事务内加锁：引擎的落账/回滚都在调用方事务内执行；
    单测直接调用时无事务可锁，跳过（不存在的行由唯一约束兜底）。
    """
    if not company_ids:
        return
    alias = ctx.get_competition_alias() or 'default'
    if not transaction.get_connection(alias).in_atomic_block:
        return
    list(CompanyFieldValue.objects.filter(company_id__in=company_ids)
         .order_by('company_id', 'pk').select_for_update().values_list('pk', flat=True))


def lock_resources(contract, *, proposed=(), rollback=False):
    """在检查插件前按固定顺序锁定公司、字段和所属区域，修改时覆盖新旧双方。"""
    from apps.competition.companies.models import Company
    from apps.competition.regions.models import Region
    from apps.competition.regions.services import company_region_names

    ids = {p['companyId'] for p in [*contract.parties, *proposed] if p.get('companyId')}
    regions = set()
    if rollback:
        for company, region in contract.effects.filter(round_no=contract.round_no).values_list(
                'company_id', 'region_id'):
            ids.add(company)
            if region:
                regions.add(region)
    companies = list(Company.objects.filter(pk__in=ids).order_by('pk').select_for_update())
    _lock_company_field_rows(ids)
    names = {name for company in companies for name in company_region_names(company)}
    if names:
        regions.update(Region.objects.filter(name__in=names).values_list('pk', flat=True))
    if regions:
        list(Region.objects.filter(pk__in=regions).order_by('pk').select_for_update()
             .values_list('pk', flat=True))

def apply_effects(contract: Contract, effects, *, source, operator, basis=None):
    """落账：单事务内读当前值 → 计算后值 → 写字段值 + 不可变审计 + 字段日志。

    区域字段（``effect.region`` 非空）先校验公司所属区域再落账。
    补录（``basis`` 非空）：同一合同内多个效果按内存叠加；标记为财年定时器的实体字段（产能/开采上限等）
    只写历史审计、不回写当前值，避免污染当前财年（当前值可能已由 FY 定时器按配置改过）。
    """
    companies = party_company_map(contract)
    fiscal_year = contract.fiscal_year
    effects = list(effects)
    definition_for = _definitions_lookup()

    # 锁住涉及公司的全部字段行：两份合同并发落账同一 (公司, 字段) 的裸读-改-写会丢失更新
    # （手工写入与股票结算均有 CAS/行锁，合同路径此前缺失）。不存在的行由唯一约束兜底。
    _lock_company_field_rows({
        company.id for company in companies.values() if company is not None
    })

    resources = {}
    for item in effects:
        owner = resolve_effect_company(item, companies)
        resources.setdefault(owner.pk, set()).add(ALL_FIELDS if getattr(item, 'region', '') else item.field)
    assert_available(contract, resources)
    overrides = {}
    effect_rows = []
    for effect in effects:
        if getattr(effect, 'region', ''):
            effect_rows.append(apply_region_effect(
                contract, effect, companies, source=source, operator=operator)
            )
            continue
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
        if definition is not None and (definition.formula or definition.is_calculated):
            raise ContractError(f'公司字段 {effect.field} 由公式计算，不能通过合同修改')
        if definition is None and not CompanyFieldValue.objects.filter(
                company=company, field_key=effect.field, fiscal_year__isnull=True).exists():
            raise ContractError(f'公司字段 {effect.field} 未定义，无法落账')
        snapshot = company_definition_snapshot(definition)
        data_table = snapshot.get('data_table') or (
            definition.data_table if definition else IndustryField.DataTable.ENTITY)
        snapshot['data_table'] = data_table
        sync_expected = bool(
            contract.is_backfill
            and definition is not None
            and data_table == IndustryField.DataTable.FINANCE
            and not snapshot.get('timer_enabled') and not definition.formula
        )
        ensure_numeric_effect(
            definition.field_type if definition else '',
            effect.op, effect.value,
            definition.name if definition else effect.field,
        )
        key = (company.id, effect.field)
        if basis is not None:
            before = overrides[key] if key in overrides else _basis_value(
                company, effect.field, basis)
        else:
            before = _read_value(company, effect.field, fiscal_year)
        after = effect_after(before, effect.op, effect.value)

        wrote = False
        if basis is not None:
            overrides[key] = after
            skip_timer_entity = bool(
                definition
                and data_table == IndustryField.DataTable.ENTITY
                and snapshot.get('timer_enabled')
            )
            if not skip_timer_entity:
                if data_table == IndustryField.DataTable.ENTITY:
                    # 历史快照和当前库存分别计算，不能把历史余额覆盖到当前行。
                    row = CompanyFieldValue.objects.filter(
                        company=company, field_key=effect.field, fiscal_year=None).first()
                    live_before = row.value if row else before
                    live_after = effect_after(live_before, effect.op, effect.value)
                else:
                    live_before, live_after = before, after
                _write_value(company, effect.field, live_after, fiscal_year,
                             data_table=data_table)
                wrote = True
        else:
            _write_value(company, effect.field, after, fiscal_year,
                         data_table=data_table)
            wrote = True

        contract_effect = ContractFieldEffect.objects.create(
            contract=contract, company=company, field_key=effect.field,
            op=effect.op, value_raw=effect.value,
            before_raw=before, after_raw=after, round_no=contract.round_no,
            definition_snapshot=snapshot,
            backfill_sync_expected=sync_expected,
        )
        effect_rows.append(contract_effect)
        if wrote:
            if basis is not None:
                before, after = live_before, live_after
            target_fy = _resolve_target_fy(
                company, effect.field, fiscal_year, data_table)
            record_field_change(
                target=FieldChange.Target.COMPANY,
                company=company, field_key=effect.field,
                fiscal_year=target_fy, op=effect.op, value=effect.value,
                before=before, after=after, source=source,
                contract=contract, effect=contract_effect,
                round_no=contract.round_no, role=FieldChange.Role.EFFECT,
                operator=operator,
            )
        write_field_log(
            company=company, field_key=effect.field, op=effect.op,
            before=before, after=after, source=source, contract=contract,
            round_no=contract.round_no, operator=operator,
        )
    if any(not getattr(effect, 'region', '') for effect in effects):
        _notify_companies_changed(ctx.get_competition_id(), reason='contract')
    if any(getattr(effect, 'region', '') for effect in effects):
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'contract'})
    return effect_rows

def _effect_data_table(effect, company, definition_for):
    snapshot = effect.definition_snapshot if isinstance(
        effect.definition_snapshot, dict) else {}
    if snapshot.get('data_table'):
        return snapshot['data_table']
    definition = definition_for(company, effect.field_key) if company else None
    return (
        definition.data_table if definition
        else IndustryField.DataTable.ENTITY
    )


def _effect_backfill_timer_entity(effect, company, definition_for):
    snapshot = effect.definition_snapshot if isinstance(
        effect.definition_snapshot, dict) else {}
    if snapshot:
        return (
            snapshot.get('data_table') == IndustryField.DataTable.ENTITY
            and bool(snapshot.get('timer_enabled'))
        )
    definition = definition_for(company, effect.field_key) if company else None
    return bool(
        definition
        and definition.data_table == IndustryField.DataTable.ENTITY
        and definition.timer_enabled
    )


def _primary_field_change(effect):
    return FieldChange.objects.filter(
        effect=effect, role=FieldChange.Role.EFFECT,
    ).order_by('id').first()


def _legacy_changes_for(target, definition_for):
    """原始落账和补录同步撤销均需纳入同一值行上仍生效的旧合同。"""
    year = target.fiscal_year
    # 仅接受能逐笔验证的老效果。未记录的历史变更不能靠当前余额猜测。
    from django.db.models import Exists, F, OuterRef
    tracked = FieldChange.objects.filter(effect_id=OuterRef('pk'), role=FieldChange.Role.EFFECT)
    related = ContractFieldEffect.objects.filter(~Exists(tracked),
        field_key=target.field_key, region_id=target.region_id,
        round_no=F('contract__round_no'), contract__deleted_at=None,
    ).exclude(contract__status='CANCELLED')
    if not target.region_id:
        related = related.filter(company_id=target.company_id)
    if year:
        related = related.filter(contract__fiscal_year=year)
    legacy = {}
    for old in related.select_related('contract', 'company'):
        if not old.region_id:
            finance = _effect_data_table(old, old.company, definition_for) == IndustryField.DataTable.FINANCE
            if (not finance and year) or (finance and not year and old.contract.fiscal_year_id):
                continue
        if old.contract.is_backfill:
            if not old.region_id and _effect_backfill_timer_entity(old, old.company, definition_for):
                continue
            raise ContractError('历史补录缺少主流水，请先对账')
        legacy[old.pk] = legacy_change(old, year)
    return legacy


def rollback_round(contract: Contract, *, operator, round_no=None):
    """回滚当前轮次：按落账快照/变更链重放，保留后续其他操作的语义。"""
    fiscal_year = contract.fiscal_year
    target_round = contract.round_no if round_no is None else round_no
    effects = list(contract.effects.filter(
        round_no=target_round).order_by('-created_at', '-id'))
    if not effects:
        return
    if ContractRollback.objects.filter(
            contract=contract, round_no=target_round,
            scope=ContractRollback.Scope.ROUND).exists():
        raise ContractError('该轮次已回滚，不能重复回滚')

    from apps.competition.companies.models import Company
    from apps.competition.regions.services import (
        current_region_fiscal_year, lock_region_value, write_region_value,
    )

    # 其他合同的修改冻结期间禁止回滚改写字段（本合同自己的冻结除外——修改重落账流程需要）
    rollback_company_ids = {
        effect.company_id for effect in effects if effect.company_id
    }
    if rollback_company_ids:
        resources = {}
        for item in effects:
            resources.setdefault(item.company_id, set()).add(ALL_FIELDS if item.region_id else item.field_key)
        assert_available(contract, resources)
        # 行锁：与 apply_effects 同口径，防并发落账/回滚丢失更新
        _lock_company_field_rows(rollback_company_ids)

    definition_for = _definitions_lookup()
    primary_by_effect = {
        effect.id: _primary_field_change(effect) for effect in effects
    }
    excluded_change_ids = {
        change.id for change in primary_by_effect.values() if change is not None
    }

    def reverse(effect, primary, year, current):
        if primary is None and contract.is_backfill:
            raise ContractError('缺少补录主流水，请先核对历史值和同步记录')
        target = primary or legacy_change(effect, year)
        legacy = _legacy_changes_for(target, definition_for)
        if primary is None:
            legacy[effect.pk] = target
        excluded_change_ids.update(-e.pk for e in effects)
        return revert_change_value(target, current, exclude_ids=excluded_change_ids,
                                   legacy=legacy.values())

    for effect in effects:
        company = Company.objects.filter(pk=effect.company_id).first()
        if effect.region_id:
            from .freeze import assert_region_writable
            assert_region_writable(effect.region_id, effect.field_key, contract)
            region = effect.region
            if region is None:
                continue
            primary = primary_by_effect.get(effect.id)
            target_fy = (
                primary.fiscal_year if primary is not None
                else (fiscal_year or current_region_fiscal_year())
            )
            locked_fy, row = lock_region_value(
                region.id, effect.field_key, None, fiscal_year=target_fy)
            current = row.value
            after, inverse_op, _used_chain = reverse(effect, primary, locked_fy, current)
            write_region_value(
                region.id, effect.field_key, after, fiscal_year=locked_fy)
            rollback_change = record_field_change(
                target=FieldChange.Target.REGION,
                company=company, region=region, field_key=effect.field_key,
                fiscal_year=locked_fy, op=ops.SET, value=after,
                before=current, after=after,
                source=FieldLog.Source.CONTRACT_ROLLBACK,
                contract=contract, effect=effect, round_no=target_round,
                role=FieldChange.Role.ROLLBACK, operator=operator,
            )
            excluded_change_ids.add(rollback_change.id)
            write_field_log(
                company=company, region=region, field_key=effect.field_key,
                op=inverse_op, before=current, after=after,
                source=FieldLog.Source.CONTRACT_ROLLBACK,
                contract=contract, round_no=target_round, operator=operator,
                fiscal_year=locked_fy,
            )
            continue
        if company is None:
            continue
        if (contract.is_backfill
                and _effect_backfill_timer_entity(
                    effect, company, definition_for)):
            continue
        primary = primary_by_effect.get(effect.id)
        data_table = _effect_data_table(effect, company, definition_for)
        target_fy = (
            primary.fiscal_year if primary is not None
            else _resolve_target_fy(
                company, effect.field_key, fiscal_year, data_table)
        )
        row = CompanyFieldValue.objects.filter(
            company=company, field_key=effect.field_key,
            fiscal_year=target_fy,
        ).first()
        current = row.value if row is not None else _read_value(
            company, effect.field_key, target_fy)
        after, inverse_op, _used_chain = reverse(effect, primary, target_fy, current)
        _upsert_field_value_row(company, effect.field_key, target_fy, after)
        rollback_change = record_field_change(
            target=FieldChange.Target.COMPANY,
            company=company, field_key=effect.field_key,
            fiscal_year=target_fy, op=ops.SET, value=after,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, effect=effect, round_no=target_round,
            role=FieldChange.Role.ROLLBACK, operator=operator,
        )
        excluded_change_ids.add(rollback_change.id)
        write_field_log(
            company=company, field_key=effect.field_key, op=inverse_op,
            before=current, after=after,
            source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
        )

    changed_fields = {}
    historical_formulas = {}
    recompute_contract_companies(
        contract, operator=operator, log_source=FieldLog.Source.CONTRACT_ROLLBACK,
        changed_fields=changed_fields, round_no=target_round, historical_formulas=historical_formulas)
    _refresh_backfill_snapshots(
        contract, round_no=target_round, changed_fields=changed_fields,
        update_backup=not contract.is_backfill, historical_formulas=historical_formulas,
    )
    if any(effect.region_id is None for effect in effects):
        _notify_companies_changed(ctx.get_competition_id(), reason='contract')
    if any(effect.region_id is not None for effect in effects):
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'contract-rollback'})
    ContractRollback.objects.create(
        contract=contract, round_no=target_round,
        scope=ContractRollback.Scope.ROUND,
        operator_id=getattr(operator, 'id', None),
        operator_username=getattr(operator, 'username', ''),
    )
