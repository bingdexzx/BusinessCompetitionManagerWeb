"""合同效果取值/算子（公司字段与区域字段共用的纯逻辑）。"""

from decimal import Decimal, InvalidOperation

from plugins_runtime import ops

from .errors import ContractError


def resolve_effect_company(effect, companies: dict):
    """``Effect.company`` 可以是参与方角色或公司名。"""
    if effect.company in companies:
        return companies[effect.company]
    for company in companies.values():
        if company.name == effect.company:
            return company
    raise ContractError(f'效果指向未知公司/角色：{effect.company}')


def ensure_numeric_effect(field_type, op: str, value, field_label: str = '') -> None:
    """NUMBER 字段的写入类型校验：拒绝布尔/容器/非数值字符串，避免静默按 0 落账。

    ``SET None`` 视为清空，允许；ADD/SUB 必须给数值。
    """
    if str(field_type or '').upper() != 'NUMBER':
        return
    label = field_label or '该字段'
    if value is None and op == ops.SET:
        return
    if isinstance(value, bool) or isinstance(value, (dict, list, tuple, set)):
        raise ContractError(f'{label} 是数值字段，不能写入 {type(value).__name__}')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ContractError(f'{label} 是数值字段，写入值不是数字：{value!r}')
    if not number.is_finite():
        raise ContractError(f'{label} 是数值字段，写入值必须是有限数字：{value!r}')


def effect_after(before, op: str, value):
    """算子计算（ADD/SUB/SET…），统一由 plugins_runtime.ops 实现。"""
    return ops.apply(before, op, value)
