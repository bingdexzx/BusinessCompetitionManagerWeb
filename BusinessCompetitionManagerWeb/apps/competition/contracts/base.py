"""合同引擎共享基元：加载插件模块、参与方公司映射、落账后重算与通知。

被 effects/context/backfill 等子模块共用的低层函数，避免各子模块反向依赖 engine。"""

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

def load_contract_module(contract: Contract):
    """按合同锁定的插件版本加载合同类型插件。"""
    from apps.competition.contracts.services import contract_module_for
    return contract_module_for(contract.contract_type_key, contract.plugin_version)

def party_company_map(contract: Contract) -> dict:
    """参与方角色 → 公司（一次批量查询，保持 parties 顺序）。"""
    from apps.competition.companies.models import Company

    ids = [p.get('companyId') for p in contract.parties if p.get('companyId')]
    companies = {
        c.id: c
        for c in Company.objects.filter(pk__in=ids).select_related('region')
    } if ids else {}
    out = {}
    for p in contract.parties:
        company = companies.get(p.get('companyId'))
        if company is not None:
            out[p['role']] = company
    return out

def _assert_backfill_backup(contract: Contract):
    from apps.competition.fiscal.models import FiscalYearBackup

    backup_company_ids = set(
        FiscalYearBackup.objects
        .filter(fiscal_year_id=contract.fiscal_year_id)
        .values_list('company_id', flat=True)
    )
    if not backup_company_ids:
        raise ContractError('缺少财年末备份快照，无法执行补录')
    party_company_ids = {
        int(p.get('companyId')) for p in (contract.parties or [])
        if p.get('companyId')
    }
    missing = party_company_ids - backup_company_ids
    if missing:
        raise ContractError(
            f'财年末备份缺少 {len(missing)} 家参与公司，无法执行补录'
        )

def recompute_contract_companies(contract: Contract, *, operator=None,
                                 log_source=None, changed_fields=None,
                                 round_no=None):
    """重算合同涉及公司的公式字段，有变化时通知前端刷新公司页。

    财年字段按合同财年读取/写入，实体字段则按无财年口径；补录同样重算，
    并把实际变化的公式键回传给调用方用于刷新目标财年快照。
    """
    from apps.common import context as ctx

    if ctx.get_competition_id() is None:
        # 没有比赛上下文（如账本重演/脚本直接调用）时跳过重算，避免越界访问比赛库
        return 0
    from apps.competition.companies.models import Company
    from apps.competition.industries.services import recompute_company_fields

    target_round = contract.round_no if round_no is None else round_no
    company_ids = {
        e.company_id for e in ContractFieldEffect.objects.filter(
            contract=contract, round_no=target_round, region__isnull=True)
    }
    changed = 0
    for company_id in company_ids:
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            continue
        keys = None
        if changed_fields is not None:
            keys = changed_fields.setdefault(company_id, set())
        changed += recompute_company_fields(
            company, fiscal_year=contract.fiscal_year, operator=operator,
            log_source=log_source or FieldLog.Source.CALC, changed_keys=keys)
    if changed:
        from apps.common import context as ctx

        _notify_companies_changed(ctx.get_competition_id(), reason='recompute')
    return changed

def _notify_companies_changed(competition_id, *, reason: str = 'recompute'):
    """重算写在合同事务里：提交后再广播，避免前端读到未提交值。"""
    if not competition_id:
        return
    from apps.common.broadcast import emit_resource_changed_after_commit

    emit_resource_changed_after_commit(
        competition_id, 'companies', 'updated', {'reason': reason})


def _upsert_field_value_row(company, field_key, target_fy, value):
    """写字段值行：不存在则建行，存在则 value 更新且 version+1（供前端 CAS）。"""
    row, created = CompanyFieldValue.objects.get_or_create(
        company=company, field_key=field_key, fiscal_year=target_fy,
        defaults={'value': value, 'version': 1},
    )
    if not created:
        row.value = value
        row.version += 1
        row.save(update_fields=['value', 'version', 'updated_at'])
    return row


def _definitions_lookup():
    """返回 definition_for(company, field_key)：按公司缓存 industry field map。"""
    from apps.competition.industries.services import company_industry_field_map

    cache = {}

    def definition_for(company, field_key):
        if company.id not in cache:
            cache[company.id] = company_industry_field_map(
                company, IndustryField.objects.all())
        return cache[company.id].get(field_key)

    return definition_for


def company_definition_snapshot(definition):
    """落账时产业字段定义快照；空表示旧数据，回滚时回退当前定义。"""
    if definition is None:
        return {}
    return {
        'scope': 'COMPANY',
        'field_id': definition.pk,
        'industry_key': definition.industry_key,
        'field_type': definition.field_type,
        'data_table': definition.data_table,
        'formula': definition.formula,
        'is_calculated': definition.is_calculated,
        'default_value': definition.default_value,
        'timer_enabled': definition.timer_enabled,
        'timer_trigger': definition.timer_trigger,
        'timer_op': definition.timer_op,
        'timer_value': definition.timer_value,
        'timer_value_field': definition.timer_value_field,
        'plugin_key': definition.plugin_key,
        'plugin_version': definition.plugin_version,
    }


def region_definition_snapshot(field):
    """落账时区域字段定义快照。"""
    if field is None:
        return {}
    return {
        'scope': 'REGION',
        'field_id': field.pk,
        'field_type': field.field_type,
        'default_value': field.default_value,
        'formula': field.formula,
        'timer_enabled': field.timer_enabled,
        'timer_trigger': field.timer_trigger,
        'timer_op': field.timer_op,
        'timer_value': field.timer_value,
        'timer_value_field': field.timer_value_field,
    }
