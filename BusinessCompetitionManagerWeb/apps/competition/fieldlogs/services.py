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


def revert_change_value(change, current, *, exclude_ids=None):
    """回滚一条字段变更并保留后续操作。

    有完整后续变更链且重放结果与当前值一致时，从本条操作前值重新重放后续
    操作（尤其适用于标量/列表 SET 回滚，不覆盖后续修改）；否则退回单条逆运算，
    兼容旧数据和存在未记录外部写入的场景。返回 ``(after, inverse_op, used_chain)``。
    """
    from copy import deepcopy

    from plugins_runtime import ops

    excluded = set(exclude_ids or ())
    later = [
        item for item in later_field_changes(change)
        if item.id not in excluded
    ]
    if later:
        replayed = apply_field_changes(deepcopy(change.before_raw), later)
        return replayed, ops.SET, True
    after, inverse_op = ops.inverse_apply(
        current, change.op, change.value_raw,
        change.before_raw, change.after_raw,
    )
    return after, inverse_op, False
