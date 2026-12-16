"""插件结构体 + 构造函数（写 INPUT_SCHEMA / PARTY_ROLES / FIELDS 时更省事）。

推荐写法：

    INPUT_SCHEMA: InputSchema = [
        number_field("quantity", "数量", min=1),
        ref_field("city", "交货城市", table="cities"),
        list_field("materials", "原料清单", table="materials", item_label="原料"),
    ]
    PARTY_ROLES: PartyRoles = [party_role("buyer", "买方"), party_role("seller", "卖方")]

所有构造函数都会在编辑器里校验参数名/类型；运行时不依赖本包（常量只是普通 dict/list）。
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

# 基础数据类型完全动态：表名可以是数据建模中创建的类型键（如 materials、parts，
# 或任何新类型）；运行时会按当前比赛的数据类型校验是否存在。
TableName = str
FieldType = str


class InputField(TypedDict):
    """一个输入项。

    ``REF:<表>`` 是单选，合同里保存 ``{'id', 'name'}``；插件经 ctx 读到
    ``{'id', 'name', 'data'}``。``LIST:<表>`` 是多选（每行数量隐含），
    保存有序的 ``[{'id', 'name', 'quantity'}]``；插件经 ctx 读到每行再带
    ``data`` 的富列表。普通输入项保持原样。
    """

    key: str
    label: str
    type: str
    optional: NotRequired[bool]
    itemLabel: NotRequired[str]
    minItems: NotRequired[int]
    min: NotRequired[float]
    max: NotRequired[float]
    options: NotRequired[list[str]]


InputSchema = list[InputField]


class PartyRole(TypedDict):
    """参与方角色。"""

    role: str
    label: str
    optional: NotRequired[bool]


PartyRoles = list[PartyRole]


IndustryFieldType = Literal['NUMBER', 'TEXT', 'BOOL', 'REF', 'DATE', 'DICT', 'LIST']


class IndustryFieldSpec(TypedDict):
    """产业插件 FIELDS 的一项；DICT/LIST 用原生 dict/list 存值。"""

    key: str
    name: str
    type: str
    table: str
    default: NotRequired[Any]
    formula: NotRequired[str]
    group: NotRequired[str]
    timerEnabled: NotRequired[bool]
    timerTrigger: NotRequired[str]
    timerOp: NotRequired[str]
    timerValue: NotRequired[Any]
    timerValueField: NotRequired[str]


# ---------------------------------------------------------------- 构造函数
def number_field(key: str, label: str, min: float | None = None,
                 max: float | None = None, optional: bool = False) -> InputField:
    """数值输入项（NUMBER）。"""
    field: InputField = {'key': key, 'label': label, 'type': 'NUMBER'}
    if min is not None:
        field['min'] = min
    if max is not None:
        field['max'] = max
    if optional:
        field['optional'] = True
    return field


def text_field(key: str, label: str, optional: bool = False) -> InputField:
    """文本输入项（TEXT）。"""
    field: InputField = {'key': key, 'label': label, 'type': 'TEXT'}
    if optional:
        field['optional'] = True
    return field


def bool_field(key: str, label: str, optional: bool = False) -> InputField:
    """开关输入项（BOOLEAN）。"""
    field: InputField = {'key': key, 'label': label, 'type': 'BOOLEAN'}
    if optional:
        field['optional'] = True
    return field


def ref_field(key: str, label: str, table: TableName,
              optional: bool = False) -> InputField:
    """单选下拉（REF:<表>）：界面按 ID 选条目，插件收到 ``{id, name, data}``。"""
    field: InputField = {'key': key, 'label': label, 'type': f'REF:{table}'}
    if optional:
        field['optional'] = True
    return field


def list_field(key: str, label: str, table: TableName, item_label: str,
               optional: bool = False) -> InputField:
    """多选下拉（LIST:<表>）：每行固定带数量，插件收到有序富行列表。"""
    field: InputField = {
        'key': key, 'label': label, 'type': f'LIST:{table}', 'itemLabel': item_label,
    }
    if optional:
        field['optional'] = True
    return field


def party_role(role: str, label: str, optional: bool = False) -> PartyRole:
    """参与方角色；role 会作为 ctx.party(role) / Effect(company=role) 的键。"""
    item: PartyRole = {'role': role, 'label': label}
    if optional:
        item['optional'] = True
    return item


def industry_number_field(key: str, name: str, table: str = 'entity',
                          default: float | None = 0, group: str = '',
                          timer_enabled: bool = False,
                          timer_trigger: str = 'FY_START',
                          timer_op: str = '', timer_value: Any = None,
                          timer_value_field: str = '') -> IndustryFieldSpec:
    """产业数值字段（NUMBER）——注意与合同输入项的 ``number_field`` 区分。"""
    return industry_field(key, name, 'NUMBER', table, default, '', group,
                          timer_enabled, timer_trigger, timer_op, timer_value,
                          timer_value_field)


def industry_text_field(key: str, name: str, table: str = 'entity',
                        default: str = '', group: str = '',
                        timer_enabled: bool = False,
                        timer_trigger: str = 'FY_START',
                        timer_op: str = '', timer_value: Any = None,
                        timer_value_field: str = '') -> IndustryFieldSpec:
    """产业文本字段（TEXT）——注意与合同输入项的 ``text_field`` 区分。"""
    return industry_field(key, name, 'TEXT', table, default, '', group,
                          timer_enabled, timer_trigger, timer_op, timer_value,
                          timer_value_field)


def industry_bool_field(key: str, name: str, table: str = 'entity',
                        default: bool = False, group: str = '',
                        timer_enabled: bool = False,
                        timer_trigger: str = 'FY_START',
                        timer_op: str = '', timer_value: Any = None,
                        timer_value_field: str = '') -> IndustryFieldSpec:
    """产业开关字段（BOOL）——注意与合同输入项的 ``bool_field`` 区分。"""
    return industry_field(key, name, 'BOOL', table, default, '', group,
                          timer_enabled, timer_trigger, timer_op, timer_value,
                          timer_value_field)


def industry_dict_field(key: str, name: str, table: str = 'entity',
                        default: dict | None = None, group: str = '',
                        timer_enabled: bool = False, timer_trigger: str = 'FY_START',
                        timer_op: str = '', timer_value: Any = None,
                        timer_value_field: str = '') -> IndustryFieldSpec:
    """产业字典字段（DICT）：值是 JSON 对象；效果 ADD 同名键数值相加、SUB 逐键减数值。"""
    return industry_field(
        key, name, 'DICT', table, default if default is not None else {}, '', group,
        timer_enabled, timer_trigger, timer_op, timer_value, timer_value_field)


def industry_list_field(key: str, name: str, table: str = 'entity',
                        default: list | None = None, group: str = '',
                        timer_enabled: bool = False, timer_trigger: str = 'FY_START',
                        timer_op: str = '', timer_value: Any = None,
                        timer_value_field: str = '') -> IndustryFieldSpec:
    """产业列表字段（LIST）：值是 JSON 数组；效果 ADD 并集去重追加、SUB 移除值。"""
    return industry_field(
        key, name, 'LIST', table, default if default is not None else [], '', group,
        timer_enabled, timer_trigger, timer_op, timer_value, timer_value_field)


def industry_field(key: str, name: str, type: str = 'NUMBER',
                   table: Literal['entity', 'finance'] = 'entity',
                   default: Any = None, formula: str = '', group: str = '',
                   timer_enabled: bool = False,
                   timer_trigger: Literal['FY_START', 'FY_END'] = 'FY_START',
                   timer_op: str = '', timer_value: Any = None,
                   timer_value_field: str = '') -> IndustryFieldSpec:
    """产业字段（写 FIELDS 用）；公式实时重算，财年定时器按操作与固定值/引用字段执行。"""
    field: IndustryFieldSpec = {'key': key, 'name': name, 'type': type, 'table': table}
    if default is not None:
        field['default'] = default
    if formula:
        field['formula'] = formula
    if group:
        field['group'] = group
    source_field = str(timer_value_field or '').strip()
    if timer_enabled or timer_op or timer_value is not None or source_field:
        field['timerEnabled'] = True
        field['timerTrigger'] = str(timer_trigger or 'FY_START').upper()
        if timer_op:
            field['timerOp'] = str(timer_op).upper()
        if timer_value is not None:
            field['timerValue'] = timer_value
        if source_field:
            field['timerValueField'] = source_field
    return field
