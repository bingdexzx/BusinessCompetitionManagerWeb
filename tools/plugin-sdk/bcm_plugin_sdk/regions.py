"""区域字段定义（region-fields.json）的类型与构造函数。

区域字段是比赛级定义（所有区域共用），值按区域存。格式：

    {"fields": [region_field("market_capacity", "市场容量", "NUMBER", default=100)]}

公司「所在区域」包含该区域名时，可通过合同修改该区域字段的值。
财年定时器（timerEnabled/timerTrigger/timerOp/timerValue）作用于每个区域的当前值。
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

RegionFieldType = Literal['NUMBER', 'TEXT', 'BOOL', 'DATE']


class RegionFieldSpec(TypedDict):
    """一个区域字段定义。"""

    key: str
    name: str
    type: RegionFieldType
    default: NotRequired[Any]
    formula: NotRequired[str]
    visible: NotRequired[bool]
    timerEnabled: NotRequired[bool]
    timerTrigger: NotRequired[str]
    timerOp: NotRequired[str]
    timerValue: NotRequired[Any]
    timerValueField: NotRequired[str]


class RegionFieldsDocument(TypedDict):
    """region-fields.json 顶层结构。"""

    fields: list[RegionFieldSpec]


def region_field(key: str, name: str, type: RegionFieldType = 'NUMBER', *,
                 default: Any = None, formula: str = '',
                 visible: bool = True, timer_enabled: bool = False,
                 timer_trigger: str = 'FY_START', timer_op: str = '',
                 timer_value: Any = None,
                 timer_value_field: str = '') -> RegionFieldSpec:
    """构造一个区域字段定义（type 只能是 NUMBER/TEXT/BOOL/DATE）。

    ``visible=False`` 时写入 ``"visible": false``（不在区域总览展示）；默认不写（展示）。
    财年定时器在财年开始/结束时对每个区域的当前值执行 SET/ADD/SUB；值可固定，
    也可用 timer_value_field 引用本区域其它字段（后者优先）。
    """
    field: RegionFieldSpec = {'key': key, 'name': name, 'type': type}
    if default is not None:
        field['default'] = default
    if formula:
        field['formula'] = formula
    if not visible:
        field['visible'] = False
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


def region_fields_document(fields: list[RegionFieldSpec]) -> RegionFieldsDocument:
    """把字段列表包成 region-fields.json 的顶层结构。"""
    return {'fields': fields}
