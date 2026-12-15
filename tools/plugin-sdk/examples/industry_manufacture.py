"""示例：产业插件（字段 + 公式 + 财年定时器配置）。"""

from __future__ import annotations

from bcm_plugin_sdk import IndustryFieldSpec, industry_field

INDUSTRY_KEY = 'manufacture_demo'
INDUSTRY_NAME = '示例制造业'

FIELDS: list[IndustryFieldSpec] = [
    industry_field('cash', '现金', table='finance', default=100000, group='财务'),
    industry_field('capacity', '产能', table='entity', default=10, group='经营'),
    industry_field('loan_limit', '贷款额度', table='finance',
                   formula='cash * 0.5', group='财务'),
    industry_field('labor_used', '本财年已配置劳动力', table='entity', default=0,
                   timer_enabled=True, timer_trigger='FY_START',
                   timer_op='SET', timer_value=0),
]
