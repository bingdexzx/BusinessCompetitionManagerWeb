"""bcm-plugin-sdk：编写比赛包插件时的类型提示与开发辅助（运行时不依赖）。

提供：
- ContractContext / IndustryContext / Effect：ctx 方法、参数说明与补全；
- INPUT_SCHEMA / PARTY_ROLES / FIELDS 的类型与构造函数（自动补全、少写错）；
- 产业字段与区域字段可声明财年定时器（timer_enabled / timer_trigger / timer_op / timer_value / timer_value_field）；
- TableName / FieldType：表名、输入类型的字面量约束。

本地校验器、runner 和 CLI 在开发工具模块中，不属于插件运行时 API：
``bcm_plugin_sdk.validate``、``bcm_plugin_sdk.runner``、``python -m bcm_plugin_sdk``。
插件运行时只允许使用本模块导出的 ctx 类型与构造函数。

插件里推荐用 TYPE_CHECKING 导入（运行时不需要本包）：

    from typing import TYPE_CHECKING
    if TYPE_CHECKING:
        from bcm_plugin_sdk import ContractContext, Effect, InputSchema, PartyRoles
        from bcm_plugin_sdk import number_field, list_field, party_role

校验：

    python -m bcm_plugin_sdk check plugins/contract_x.py
"""

from ._runtime.api import ContractContext, Effect, IndustryContext
from .regions import (
    RegionFieldSpec,
    RegionFieldType,
    RegionFieldsDocument,
    region_field,
    region_fields_document,
)
from .schema import (
    FieldType,
    IndustryFieldSpec,
    IndustryFieldType,
    InputField,
    InputSchema,
    ListSubField,
    PartyRole,
    PartyRoles,
    TableName,
    bool_field,
    industry_bool_field,
    industry_dict_field,
    industry_field,
    industry_list_field,
    industry_number_field,
    industry_text_field,
    list_field,
    list_sub_field,
    number_field,
    party_role,
    ref_field,
    text_field,
)
from .validate import validate_file, validate_source

__all__ = [
    'ContractContext',
    'Effect',
    'IndustryContext',
    'InputField',
    'InputSchema',
    'ListSubField',
    'PartyRole',
    'PartyRoles',
    'IndustryFieldSpec',
    'IndustryFieldType',
    'TableName',
    'FieldType',
    'number_field',
    'text_field',
    'bool_field',
    'ref_field',
    'list_field',
    'list_sub_field',
    'party_role',
    'industry_field',
    'industry_number_field',
    'industry_text_field',
    'industry_bool_field',
    'industry_dict_field',
    'industry_list_field',
    'RegionFieldType',
    'RegionFieldSpec',
    'RegionFieldsDocument',
    'region_field',
    'region_fields_document',
    'validate_source',
    'validate_file',
]

__version__ = '1.6.0'

# 导入 ._runtime.api / .regions / .schema 时 Python 会自动把子模块挂到包属性上。
# 插件只需使用包公开的构造函数和类型；移除这些子模块属性，避免把内部模块暴露给
# 运行时插件（开发工具模块 validate/runner 不在此处导入）。
for _submodule in ('_runtime', 'regions', 'schema', 'validate'):
    globals().pop(_submodule, None)
del _submodule
