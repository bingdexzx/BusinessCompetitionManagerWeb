"""区域字段定义（region-fields.json）的类型与构造函数。

区域字段是比赛级定义（所有区域共用），值按区域存。格式：

    {"fields": [region_field("market_capacity", "市场容量", "NUMBER", default=100)]}

公司「所在区域」包含该区域名时，可通过合同修改该区域字段的值。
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


class RegionFieldsDocument(TypedDict):
    """region-fields.json 顶层结构。"""

    fields: list[RegionFieldSpec]


def region_field(key: str, name: str, type: RegionFieldType = 'NUMBER', *,
                 default: Any = None, formula: str = '',
                 visible: bool = True) -> RegionFieldSpec:
    """构造一个区域字段定义（type 只能是 NUMBER/TEXT/BOOL/DATE）。

    ``visible=False`` 时写入 ``"visible": false``（不在区域总览展示）；默认不写（展示）。
    """
    field: RegionFieldSpec = {'key': key, 'name': name, 'type': type}
    if default is not None:
        field['default'] = default
    if formula:
        field['formula'] = formula
    if not visible:
        field['visible'] = False
    return field


def region_fields_document(fields: list[RegionFieldSpec]) -> RegionFieldsDocument:
    """把字段列表包成 region-fields.json 的顶层结构。"""
    return {'fields': fields}
