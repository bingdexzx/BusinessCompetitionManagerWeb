"""落账算子（Effect op）的唯一事实源。

插件的 ``Effect(company, field, op, value)`` 里的 op 是**数据**而不是代码：
落账审计、账本重演（ledger）、回滚（engine.rollback_round）、展示词表都只依赖
本模块的纯函数，禁止再在其他地方重复实现同一套算子语义。

- 数值：``ADD``/``SUB`` 做加减（非数值按 0 计）；
- 字典：``ADD`` 合并数字（同名键数值相加，新键新增），``SUB`` 按给定键逐项减去数值；
- 列表：``ADD`` 并集去重追加，``SUB`` 移除给出的值；
- ``SET``：直接覆盖为给定值。
回滚：数值 ``ADD``/``SUB`` 走算术逆；字典/列表的 ``ADD``/``SUB`` **一律走运算/补偿逆**
（``compensate``），不再恢复整字段快照——落账后没人再动过时补偿结果等同于恢复落账前值；
之后又被改过则只撤销本条效果自己的贡献，不覆盖别人的改动。``SET`` 没有运算逆：
标量/列表恢复落账前快照，字典按顶层键补偿（只回退本条改动过的键），
避免覆盖落账后其他合同/手工对该字典的键级修改。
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


def _count(items: list, target) -> int:
    return sum(1 for item in items if item == target)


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


def _restore_snapshot(before_raw, after_raw):
    """恢复落账前值：容器字段原本没有值（引擎用 0 表示缺失）时恢复成同类型空容器。"""
    if (isinstance(before_raw, (int, float)) and not isinstance(before_raw, bool)
            and before_raw == 0 and isinstance(after_raw, (dict, list))):
        return {} if isinstance(after_raw, dict) else []
    return before_raw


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


def _compensate_dict(current, op, patch, before_raw):
    """字典冲突补偿：原有键按数值增量反向加减，本条新增的键（没人动过）删掉。"""
    result = dict(_as_dict(current))
    base = _as_dict(before_raw)
    for key, delta in _as_dict(patch).items():
        if key not in result:
            continue
        if key in base:
            # 落账前就有这个键：本条只做了数值加减，按增量反向即可，别人的改动保留
            if not isinstance(result[key], (int, float)):
                continue   # 值已被别人改成非数值：不再按数值推断
            result[key] = (_num(result[key]) - _num(delta) if op == ADD
                           else _num(result[key]) + _num(delta))
            continue
        # 本条新增的键：没人再动过就删掉；被别人继续加减过就只扣掉自己那份
        own = delta if op == ADD else -_num(delta)
        if result[key] == own:
            result.pop(key)
            continue
        if isinstance(result[key], (int, float)) and isinstance(own, (int, float)):
            rest = _num(result[key]) - _num(own)
            if rest == 0:
                result.pop(key)
            else:
                result[key] = rest
    return result


def _compensate_dict_set(current, before_raw, after_raw):
    """字典 SET 冲突补偿：按顶层键回退本条 SET 的改动，保留后续键级修改。

    - 仍等于本条 SET 写入值的键：有旧值则恢复旧值，原本不存在的键则删除；
    - 已被后续改成其它值的键：保留当前值，不覆盖；
    - 本条 SET 删除的键：若当前没有被重新写入，则补回旧值；
    - 本条 SET 未触及的键（后续新增/原有未变）：原样保留。
    """
    result = dict(_as_dict(current))
    base = dict(before_raw) if isinstance(before_raw, dict) else {}
    after = dict(after_raw) if isinstance(after_raw, dict) else {}
    for key, new_value in after.items():
        if key in result and result[key] == new_value:
            if key in base:
                result[key] = base[key]
            else:
                result.pop(key, None)
    for key, old_value in base.items():
        if key in after:
            continue
        if key not in result:
            result[key] = old_value
    return result


def _compensate_list(current, op, patch, before_raw):
    """列表冲突补偿：ADD 删掉本条追加的元素；SUB 把移除的元素按原位置插回。"""
    result = list(_as_list(current))
    base = _as_list(before_raw)
    items = _as_list(patch)
    if op == ADD:
        for item in items:
            if _contains(base, item):
                continue   # 落账前就在列表里：本条没加东西
            result = [existing for existing in result if existing != item]
        return result
    for index, item in enumerate(base):
        if not _contains(items, item):
            continue
        if _count(result, item) >= _count(base, item):
            continue   # 已被别人加回来
        result.insert(min(index, len(result)), item)
    return result


def compensate(before, op, value, before_raw, after_raw=None):
    """运算/冲突补偿：撤销本条效果自己的贡献（容器 ADD/SUB 一律走此函数，不恢复快照）。

    字典：原有键减回/加回增量，自己新增的键删掉（值被别人改过就保留）；
    列表：``ADD`` 删掉自己追加的元素，``SUB`` 把移除的元素插回原位置；
    字典 ``SET``：按键回退（只恢复仍等于本条写入值的键，保留后续键级修改）；
    类型对不上、列表/标量 ``SET``：退回落账前快照。
    """
    if op == SET:
        if (isinstance(after_raw, dict) and isinstance(before, dict)
                and (isinstance(before_raw, dict)
                     or (isinstance(before_raw, (int, float))
                         and not isinstance(before_raw, bool)
                         and before_raw == 0))):
            return _compensate_dict_set(before, before_raw, after_raw)
        return _restore_snapshot(before_raw, after_raw)
    if op not in (ADD, SUB):
        return _restore_snapshot(before_raw, after_raw)
    if isinstance(before_raw, dict) or isinstance(value, dict):
        return _compensate_dict(before, op, value, before_raw) \
            if isinstance(before, dict) else before
    if isinstance(before_raw, list) or isinstance(value, list):
        return _compensate_list(before, op, value, before_raw) \
            if isinstance(before, list) else before
    # 容器类型已被后续改动（例如字典被改成标量）：不能安全应用补偿，保留当前值
    if (_is_container(before) or _is_container(before_raw)
            or _is_container(value) or _is_container(after_raw)):
        return before
    # 防御性：普通数值 ADD/SUB 的逆（inverse_apply 正常不会走到此分支）
    inv = inverse(op)
    return apply(before, inv, value) if inv else before


def inverse_apply(before, op, value, before_raw, after_raw=None):
    """回滚一条效果 → ``(after, inverse_op)``。

    数值 ADD/SUB 用算术逆；字典/列表的 ADD/SUB 无论是否有人后续改动，一律走
    ``compensate`` 运算逆，不恢复整字段快照；标量/列表 SET 恢复落账前快照，
    字典 SET 走键级补偿。``after_raw`` 不传（旧调用）时 SET 按快照恢复。
    """
    if (_is_container(before) or _is_container(value)
            or _is_container(before_raw) or _is_container(after_raw)):
        if op in (ADD, SUB):
            return compensate(before, op, value, before_raw, after_raw), inverse(op)
        if op == SET:
            return compensate(before, op, value, before_raw, after_raw), SET
        return _restore_snapshot(before_raw, after_raw), SET
    inv = inverse(op)
    if inv is None:
        return before_raw, SET
    return apply(before, inv, value), inv
