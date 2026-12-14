"""示例：按原料清单扣减公司「原料库存」字典，并在 check 中校验库存是否足够。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bcm_plugin_sdk import ContractContext, Effect, InputSchema, PartyRoles

CONTRACT_KEY = 'inventory_check_demo'
CONTRACT_NAME = '示例：原料库存校验'

PARTY_ROLES: PartyRoles = [
    {'role': 'buyer', 'label': '买方'},
    {'role': 'seller', 'label': '卖方'},
]

INPUT_SCHEMA: InputSchema = [
    {
        'key': 'materials',
        'label': '原料清单',
        'type': 'LIST:materials',
        'itemLabel': '原料',
        'fields': [{'key': 'quantity', 'label': '数量', 'type': 'NUMBER', 'min': 0}],
    },
]


def _need(ctx: ContractContext) -> dict:
    """把清单聚合成 {原料: 数量}（字符串数量也兼容）。"""
    need: dict = {}
    for row in ctx.input_list('materials'):
        name = str(row.get('item') or '').strip()
        if not name:
            continue
        need[name] = need.get(name, 0.0) + ctx.number(row.get('quantity'))
    return need


def check(ctx: ContractContext) -> list[str]:
    stock = ctx.company_field('seller', 'raw_stock', {})
    if not isinstance(stock, dict):
        stock = {}
    problems: list[str] = []
    for name, qty in _need(ctx).items():
        have = ctx.number(stock.get(name, 0))
        if have < qty:
            problems.append(f'原料「{name}」库存不足：需要 {qty:g}，库存 {have:g}')
    return problems


def apply(ctx: ContractContext) -> list[Effect]:
    need = {name: qty for name, qty in _need(ctx).items() if qty > 0}
    # 字典 SUB 按 key 逐项相减，其它库存 key 保留
    return [Effect.sub('seller', 'raw_stock', need)]
