"""落账算子（Effect op）的唯一事实源。

插件的 ``Effect(company, field, op, value)`` 里的 op 是**数据**而不是代码：
落账审计、账本重演（ledger）、回滚（engine.rollback_round）、展示词表都只依赖
本模块的纯函数，禁止再在其他地方重复实现同一套算子语义。

- 数值：``ADD``/``SUB`` 做加减（非数值按 0 计）；
- 字典：``ADD`` 合并数字（同名键数值相加，新键新增），``SUB`` 按给定键逐项减去数值；
- 列表：``ADD`` 并集去重追加，``SUB`` 移除给出的值；
- ``SET``：直接覆盖为给定值。
容器字段的 ADD/SUB 没有算术逆，回滚统一恢复落账前快照 before_raw。
"""

ADD = 'ADD'
SUB = 'SUB'
SET = 'SET'

OPS = (ADD, SUB, SET)
OP_LABELS = {ADD: '增加', SUB: '减少', SET: '设置'}

_INVERSE = {ADD: SUB, SUB: ADD}


def is_valid(op) -> bool:
    """op 是否属于合法算子集合（Effect 构造时校验用）。"""
    return op in OPS


def label(op) -> str:
    """算子中文名（未知代号原样返回，不丢信息）。"""
    return OP_LABELS.get(op, op or '—')


def _num(value) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _as_dict(value) -> dict:
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value) -> list:
    if isinstance(value, list):
        return list(value)
    return [] if value is None else [value]


def _contains(items: list, target) -> bool:
    return any(item == target for item in items)


def _apply_dict(before, op, value):
    current = _as_dict(before)
    patch = _as_dict(value)
    if op == ADD:
        for key, delta in patch.items():
            if key in current:
                current[key] = _num(current[key]) + _num(delta)
            else:
                current[key] = delta
        return current
    if op == SUB:
        for key, delta in patch.items():
            current[key] = _num(current.get(key, 0)) - _num(delta)
        return current
    return value


def _apply_list(before, op, value):
    current = _as_list(before)
    if op == ADD:
        for item in _as_list(value):
            if not _contains(current, item):
                current.append(item)
        return current
    if op == SUB:
        removed = _as_list(value)
        return [item for item in current if not _contains(removed, item)]
    return value


def _is_container(value) -> bool:
    return isinstance(value, (dict, list))


def apply(before, op, value):
    """把 value 按算子落到 before 上，返回变更后值（未知算子按 SET 处理，兼容旧审计数据）。

    字典/列表：ADD 同名键相加/并集去重，SUB 逐键减数值/移除值；其余按数值处理。
    """
    if isinstance(before, dict) or isinstance(value, dict):
        return _apply_dict(before, op, value)
    if isinstance(before, list) or isinstance(value, list):
        return _apply_list(before, op, value)
    if op == ADD:
        return _num(before) + _num(value)
    if op == SUB:
        return _num(before) - _num(value)
    return value


def inverse(op):
    """算术逆算子：ADD↔SUB；SET（及未知算子）无逆，返回 None。"""
    return _INVERSE.get(op)


def inverse_apply(before, op, value, before_raw):
    """回滚一条效果 → ``(after, inverse_op)``。

    数值 ADD/SUB 用算术逆；SET 与容器字段（字典/列表）的 ADD/SUB 无算术逆，
    统一恢复落账前快照 before_raw。
    """
    if op in (ADD, SUB) and (
        _is_container(before) or _is_container(value) or _is_container(before_raw)
    ):
        return before_raw, SET
    inv = inverse(op)
    if inv is None:
        return before_raw, SET
    return apply(before, inv, value), inv
