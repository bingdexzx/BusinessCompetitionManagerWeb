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
    _definitions_lookup,
    _notify_companies_changed,
    _upsert_field_value_row,
    party_company_map,
    recompute_contract_companies,
)
from .freeze import (
    expire_stale_freezes,
)
from .context import (
    _basis_value,
    _read_value,
)
from .backfill import (
    _refresh_backfill_snapshots,
)

def _write_value(company, field_key, value, fiscal_year):
    """写字段值：财报写财年行、实体信息表写无财年行（version+1 供前端 CAS）；fiscal_year=None 时财报取最新财年行。"""
    from apps.competition.industries.services import company_industry_field_map

    definition = company_industry_field_map(
        company, IndustryField.objects.filter(field_key=field_key)
    ).get(field_key)
    if definition and definition.data_table == IndustryField.DataTable.FINANCE:
        if fiscal_year is not None:
            target_fy = fiscal_year
        else:
            latest = (
                CompanyFieldValue.objects
                .filter(company=company, field_key=field_key, fiscal_year__isnull=False)
                .order_by('-fiscal_year__year')
                .first()
            )
            target_fy = latest.fiscal_year if latest else None
    else:
        target_fy = None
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
    list(CompanyFieldValue.objects.filter(
        company_id__in=company_ids).select_for_update())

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

    overrides = {}
    for effect in effects:
        if getattr(effect, 'region', ''):
            apply_region_effect(
                contract, effect, companies, source=source, operator=operator)
            continue
        company = resolve_effect_company(effect, companies)
        definition = definition_for(company, effect.field)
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

        if basis is not None:
            overrides[key] = after
            skip_timer_entity = bool(
                definition
                and definition.data_table == IndustryField.DataTable.ENTITY
                and definition.timer_enabled
            )
            if not skip_timer_entity:
                _write_value(company, effect.field, after, fiscal_year)
        else:
            _write_value(company, effect.field, after, fiscal_year)

        ContractFieldEffect.objects.create(
            contract=contract, company=company, field_key=effect.field,
            op=effect.op, value_raw=effect.value,
            before_raw=before, after_raw=after, round_no=contract.round_no,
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

def rollback_round(contract: Contract, *, operator, round_no=None):
    """回滚旧落账 = 按效果审计逆序重放（修改 = 回滚 + 重做）。

    算子语义在 ``plugins_runtime.ops``：数值走算术逆；容器字段 ``ADD``/``SUB`` 走
    运算/补偿逆（不恢复整字段快照）；``SET`` 对字典按键级补偿，其余恢复落账前快照。
    """
    fiscal_year = contract.fiscal_year
    target_round = contract.round_no if round_no is None else round_no
    effects = list(contract.effects.filter(round_no=target_round).order_by('-created_at', '-id'))
    from apps.competition.regions.services import read_region_value, write_region_value

    # 其他合同的修改冻结期间禁止回滚改写字段（本合同自己的冻结除外——修改重落账流程需要）
    _rollback_company_ids = {
        effect.company_id for effect in effects
        if effect.company_id and not effect.region_id
    }
    if _rollback_company_ids:
        expire_stale_freezes()
        blocker = (
            ContractFreeze.objects
            .filter(company_id__in=_rollback_company_ids, unfrozen_at__isnull=True)
            .exclude(contract=contract)
            .select_related('contract')
            .first()
        )
        if blocker is not None:
            label = blocker.contract.unified_number or blocker.contract.id
            raise ContractError(
                f'其他合同正在修改（合同 {label}），资源冻结中，不能回滚本合同')
        # 行锁：与 apply_effects 同口径，防并发落账/回滚丢失更新
        _lock_company_field_rows(_rollback_company_ids)

    definition_for = _definitions_lookup()

    for effect in effects:
        from apps.competition.companies.models import Company
        company = Company.objects.filter(pk=effect.company_id).first()
        if effect.region_id:
            # 区域字段效果：回滚区域值（ADD/SUB 走运算逆；SET 字典按键级、其余恢复快照）
            region = effect.region
            if region is None:
                continue
            before = read_region_value(
                region.id, effect.field_key, fiscal_year=fiscal_year)
            after, inverse_op = ops.inverse_apply(
                before, effect.op, effect.value_raw, effect.before_raw,
                effect.after_raw)
            write_region_value(
                region.id, effect.field_key, after, fiscal_year=fiscal_year)
            write_field_log(
                company=company, region=region, field_key=effect.field_key, op=inverse_op,
                before=before, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
                contract=contract, round_no=target_round, operator=operator,
                fiscal_year=fiscal_year,
            )
            continue
        if company is None:
            continue
        # 与 apply_effects 的 skip_timer_entity 同口径：补录合同的财年定时器实体字段
        # 落账时只写审计、不回写当前值，回滚同样不能逆写当前值
        definition = definition_for(company, effect.field_key)
        if (contract.is_backfill and definition is not None
                and definition.data_table == IndustryField.DataTable.ENTITY
                and definition.timer_enabled):
            continue
        before = _read_value(company, effect.field_key, fiscal_year)
        after, inverse_op = ops.inverse_apply(
            before, effect.op, effect.value_raw, effect.before_raw,
            effect.after_raw)
        _write_value(company, effect.field_key, after, fiscal_year)
        write_field_log(
            company=company, field_key=effect.field_key, op=inverse_op,
            before=before, after=after, source=FieldLog.Source.CONTRACT_ROLLBACK,
            contract=contract, round_no=target_round, operator=operator,
        )

    # 回滚同样要重算公式（含补录目标财年），且补录需要同步刷新该财年快照。
    changed_fields = {}
    recompute_contract_companies(
        contract, operator=operator, log_source=FieldLog.Source.CONTRACT_ROLLBACK,
        changed_fields=changed_fields, round_no=target_round)
    if contract.is_backfill:
        _refresh_backfill_snapshots(
            contract, round_no=target_round, changed_fields=changed_fields)
    if any(effect.region_id is None for effect in effects):
        _notify_companies_changed(ctx.get_competition_id(), reason='contract')
    if any(effect.region_id is not None for effect in effects):
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'contract-rollback'})
