"""字段变更链写入与重放辅助函数。"""

from apps.competition.fieldlogs.models import FieldChange


def record_field_change(
    *, target, company=None, region=None, company_id=None, region_id=None,
    field_key, fiscal_year=None,
    op, value, before, after, source, contract=None, effect=None,
    round_no=0, role=FieldChange.Role.OTHER, operator=None,
    operator_id=None, operator_username='',
):
    """记录一次字段写入的操作语义和值行定位信息。"""
    return FieldChange.objects.create(
        target=target,
        company_id=company.pk if company is not None else company_id,
        region_id=region.pk if region is not None else region_id,
        field_key=field_key,
        fiscal_year_id=getattr(fiscal_year, 'pk', fiscal_year),
        op=op,
        value_raw=value,
        before_raw=before,
        after_raw=after,
        source=source,
        contract=contract,
        effect=effect,
        round_no=round_no,
        role=role,
        operator_id=(
            getattr(operator, 'id', None)
            if operator is not None else operator_id
        ),
        operator_username=(
            getattr(operator, 'username', '')
            if operator is not None else operator_username
        ),
    )


def apply_field_changes(value, changes):
    """按变更链顺序重放后续操作值。"""
    from plugins_runtime import ops

    current = value
    for change in changes:
        current = ops.apply(current, change.op, change.value_raw)
    return current


def later_field_changes(change):
    """同一值行、在该变更之后写入的变更链记录。"""
    filters = {
        'target': change.target,
        'field_key': change.field_key,
        'fiscal_year_id': change.fiscal_year_id,
        'id__gt': change.id,
    }
    if change.target == FieldChange.Target.COMPANY:
        filters['company_id'] = change.company_id
    else:
        filters['region_id'] = change.region_id
    query = FieldChange.objects.filter(**filters)
    return list(query.order_by('id'))


def value_history(change):
    target = ({'company_id': change.company_id} if change.target == FieldChange.Target.COMPANY
              else {'region_id': change.region_id})
    return FieldChange.objects.filter(
        target=change.target, field_key=change.field_key,
        fiscal_year_id=change.fiscal_year_id, **target).order_by('id')


def legacy_change(effect, fiscal_year):
    """虚拟主流水仅供试算，不向历史表补写。负主键与真实流水区分。"""
    return FieldChange(
        pk=-effect.pk, effect=effect, created_at=effect.created_at,
        target=FieldChange.Target.REGION if effect.region_id else FieldChange.Target.COMPANY,
        company_id=effect.company_id, region_id=effect.region_id, fiscal_year=fiscal_year,
        field_key=effect.field_key, role=FieldChange.Role.EFFECT, op=effect.op,
        value_raw=effect.value_raw, before_raw=effect.before_raw, after_raw=effect.after_raw)


def complete_history(rows, legacy=()):
    """从撤销记录找回已失效的旧起点，避免下一次撤销又把旧余额带回来。"""
    tracked = {r.effect_id for r in rows if r.role == FieldChange.Role.EFFECT}
    missing = {r.effect_id: r for r in legacy if r.effect_id not in tracked}
    for row in rows:
        if row.role != FieldChange.Role.ROLLBACK or not row.effect_id or row.effect_id in tracked:
            continue
        if any(r.effect_id == row.effect_id and r.role == FieldChange.Role.BACKFILL_SYNC for r in rows):
            continue
        missing[row.effect_id] = legacy_change(row.effect, row.fiscal_year)
    if not missing:
        return rows
    return sorted([*rows, *missing.values()], key=lambda r: (r.created_at, r.pk > 0, abs(r.pk)))


def opening_value(rows):
    from copy import deepcopy
    first = rows[0]
    value = first.before_raw
    if value == 0 and isinstance(first.after_raw, (list, dict)):
        return type(first.after_raw)()
    return deepcopy(value)


def active_changes(rows, exclude_ids=()):
    """按实际写入顺序重放。撤销记录是审计结果，不能作为独立 SET 重放。"""
    undone = {r.effect_id for r in rows if r.role == FieldChange.Role.ROLLBACK and r.effect_id}
    return [r for r in rows if r.pk not in exclude_ids and r.role != FieldChange.Role.ROLLBACK
            and r.effect_id not in undone]


def replay_value(rows, exclude_ids=()):
    rows = complete_history(rows)
    return apply_field_changes(opening_value(rows), active_changes(rows, exclude_ids))


def revert_change_value(change, current, *, exclude_ids=None, legacy=()):
    from apps.competition.contracts.errors import ContractError
    from plugins_runtime import ops

    rows = complete_history(list(value_history(change)), legacy)
    if not rows or (any(r.pk < 0 for r in rows) and
                    any(a.after_raw != b.before_raw for a, b in zip(rows, rows[1:]))):
        raise ContractError(f'字段 {change.field_key} 历史流水不连续，请先对账')
    excluded = set(exclude_ids or ()) | {change.pk}
    # 同轮同字段有多笔效果时，第一次就撤销整组，后续只补齐各自的审计记录。
    if rows[-1].pk in excluded and rows[-1].role == FieldChange.Role.ROLLBACK:
        return current, ops.SET, True
    if change.pk > 0 and isinstance(current, (list, dict)) and rows[-1].pk == change.pk and len(rows) == 1:
        after, inverse = ops.inverse_apply(current, change.op, change.value_raw,
                                           change.before_raw, change.after_raw)
        return after, inverse, False
    if rows[-1].after_raw != current or replay_value(rows) != current:
        raise ContractError(f'字段 {change.field_key} 流水与当前值不一致，请先对账')
    return replay_value(rows, excluded), ops.SET, True
