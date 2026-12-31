"""区域字段落账：校验公司所属区域 → 读写区域值 → 不可变审计 + 字段日志。"""

from apps.competition.contracts.audit import write_field_log
from apps.competition.contracts.errors import ContractError
from apps.competition.contracts.models import Contract, ContractFieldEffect
from apps.competition.contracts.values import (
    effect_after, ensure_numeric_effect, resolve_effect_company,
)
from apps.competition.regions.models import Region, RegionField
from apps.competition.regions.services import (
    company_belongs_to_region, current_region_fiscal_year,
    lock_region_value, read_region_value, write_region_value,
)


def resolve_region(name_or_id):
    """效果里的 ``region`` 可以是区域 ID 或区域名。"""
    raw = str(name_or_id or '').strip()
    if not raw:
        raise ContractError('区域字段效果缺少区域')
    region = Region.objects.filter(pk=int(raw)).first() if raw.isdigit() else None
    if region is None:
        region = Region.objects.filter(name=raw).first()
    if region is None:
        raise ContractError(f'效果指向未知区域：{name_or_id}')
    return region


def apply_region_effect(contract: Contract, effect, companies, *, source, operator):
    """区域字段落账：校验所属区域 → 读写区域值 → 审计 + 字段日志。"""
    acting_company = resolve_effect_company(effect, companies)
    from .freeze import assert_region_writable
    region = resolve_region(effect.region)
    assert_region_writable(region.pk, effect.field, contract)
    field = RegionField.objects.filter(field_key=effect.field).first()
    if field is None:
        raise ContractError(f'区域字段 {effect.field} 未定义（应由比赛包提供）')
    if (field.formula or '').strip():
        raise ContractError(
            f'区域字段「{field.name}」由公式计算，不能通过合同修改：{field.formula}')

    ensure_numeric_effect(field.field_type, effect.op, effect.value, field.name)

    # 公司「所在区域」包含该区域名时才允许通过合同修改该区域字段
    if not company_belongs_to_region(acting_company, region):
        raise ContractError(
            f'公司「{acting_company.name}」的所在区域不是「{region.name}」，不能修改该区域字段')

    from apps.competition.fieldlogs.models import FieldChange
    from apps.competition.fieldlogs.services import record_field_change
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.contracts.base import region_definition_snapshot
    from apps.competition.contracts.freeze import _assert_no_active_modification

    _assert_no_active_modification(contract)

    resolved_fy = contract.fiscal_year or current_region_fiscal_year()
    target_fy, _locked_row = lock_region_value(
        region.id, field.field_key, field.default_value,
        fiscal_year=resolved_fy,
    )
    fiscal_year = target_fy
    before = read_region_value(
        region.id, field.field_key, field.default_value, fiscal_year=target_fy)
    after = effect_after(before, effect.op, effect.value)
    write_region_value(region.id, field.field_key, after, fiscal_year=target_fy)
    current_open = current_open_fiscal_year()
    sync_expected = bool(
        contract.is_backfill
        and current_open is not None
        and not (
            contract.fiscal_year_id
            and contract.fiscal_year_id == current_open.id
        )
    )
    contract_effect = ContractFieldEffect.objects.create(
        contract=contract, company=acting_company, region=region,
        field_key=field.field_key, op=effect.op, value_raw=effect.value,
        before_raw=before, after_raw=after, round_no=contract.round_no,
        definition_snapshot=region_definition_snapshot(field),
        backfill_sync_expected=sync_expected,
    )
    write_field_log(
        company=acting_company, region=region, field_key=field.field_key,
        op=effect.op, before=before, after=after, source=source, contract=contract,
        round_no=contract.round_no, operator=operator, fiscal_year=fiscal_year,
    )
    record_field_change(
        target=FieldChange.Target.REGION,
        company=acting_company, region=region,
        field_key=field.field_key, fiscal_year=target_fy,
        op=effect.op, value=effect.value, before=before, after=after,
        source=source, contract=contract, effect=contract_effect,
        round_no=contract.round_no, role=FieldChange.Role.EFFECT,
        operator=operator,
    )
    return contract_effect
