"""合同类型：物资采购合同（2026-11）。

**记录型**合同：按清单登记要采购的物资，只校验清单完整与引用合法，
**落账不改库存、不动资金**（``apply`` 返回空效果），用于把采购意向/结算凭据落进账本。

输入口径（2026-11 调整）：清单**只填数量**，单价不进输入——
金额按条目名从基础数据取值（`ctx.item` 里的价格字段；原料按地点价），
所以「地点清单 / 科技树清单」连数量都没有，只登记条目。

清单与行字段：
- 原料 / 零件 / 产品 / 燃料 / 基建 / 仓库 / 生产线：``quantity``
- 地点、科技树：无字段（只登记条目）

``summary(ctx)['totalAmount']`` 给出按基础数据价格估算的合计金额。
"""

CONTRACT_KEY = 'wuzicaigouhetong'
CONTRACT_NAME = '物资采购合同'

PARTY_ROLES = [{'role': '买方', 'label': '买方'}, {'role': '卖方', 'label': '卖方'}]

QTY = [{'key': 'quantity', 'label': '数量', 'type': 'NUMBER', 'min': 1}]

# (清单键, 行项目名, 引用表, 行字段)；地点/科技树只登记条目，不填数量
LISTS = [
    {'key': '原料清单', 'label': '原料清单', 'itemLabel': '原料', 'table': 'materials',
     'fields': QTY},
    {'key': '零件清单', 'label': '零件清单', 'itemLabel': '零件', 'table': 'parts',
     'fields': QTY},
    {'key': '产品清单', 'label': '产品清单', 'itemLabel': '产品', 'table': 'products',
     'fields': QTY},
    {'key': '地点清单', 'label': '地点清单', 'itemLabel': '地点', 'table': 'map_nodes',
     'fields': []},
    {'key': '燃料清单', 'label': '燃料清单', 'itemLabel': '燃料', 'table': 'fuels',
     'fields': QTY},
    {'key': '科技树清单', 'label': '科技树清单', 'itemLabel': '科技树', 'table': 'tech_nodes',
     'fields': []},
    {'key': '基建清单', 'label': '基建清单', 'itemLabel': '基建', 'table': 'infrastructures',
     'fields': QTY},
    {'key': '仓库清单', 'label': '仓库清单', 'itemLabel': '仓库', 'table': 'warehouses',
     'fields': QTY},
    {'key': '生产线清单', 'label': '生产线清单', 'itemLabel': '生产线', 'table': 'production_lines',
     'fields': QTY},
]

INPUT_SCHEMA = [
    {
        'key': item['key'],
        'label': item['label'],
        'type': f"LIST:{item['table']}",
        'itemLabel': item['itemLabel'],
        'optional': True,       # 选填：只买一类物资时不用填其它清单
        'fields': [dict(field) for field in item['fields']],
    }
    for item in LISTS
]


def _num(value, default=0.0):
    """宽松数字转换：清单数量可能是字符串（导入数据）。"""
    if isinstance(value, bool):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _has_quantity(item):
    return any(field['key'] == 'quantity' for field in item['fields'])


def _rows(ctx, item):
    """读一张清单：过滤空行；只填数量的清单按数量读，其它清单只留条目。"""
    rows = []
    for row in ctx.input_list(item['key']) or []:
        name = str(row.get('item') or '').strip()
        if not name:
            continue
        rows.append({
            'item': name,
            'quantity': _num(row.get('quantity'), 1.0) if _has_quantity(item) else 1.0,
        })
    return rows


# 各清单的价格字段（ctx.item 返回的名称→数值里取）；原料走地点价，零件/产品/地点没有价格
PRICE_FIELDS = {
    'fuels': 'price_per_liter',
    'infrastructures': 'price',
    'warehouses': 'price',
    'production_lines': 'price',
    'tech_nodes': 'research_cost',
}


def unit_price(ctx, item, name):
    """条目单价：按条目名从基础数据取值（原料按地点价；无价格字段的返回 0）。"""
    table = item['table']
    if table == 'materials':
        price = ctx.price(name)
        return 0.0 if price is None else float(price)
    field = PRICE_FIELDS.get(table)
    if not field:
        return 0.0
    detail = ctx.item(table, name) or {}
    value = detail.get(field)
    return 0.0 if value is None else float(value)


def summary(ctx):
    """各清单行数、按基础数据价估算的金额，以及合计（只读，供 check/界面使用）。"""
    out = {'lists': {}, 'rows': 0, 'totalAmount': 0.0}
    for item in LISTS:
        rows = _rows(ctx, item)
        amount = round(sum(unit_price(ctx, item, row['item']) * row['quantity']
                           for row in rows), 2)
        out['lists'][item['key']] = {
            'label': item['label'],
            'count': len(rows),
            'amount': amount,
        }
        out['rows'] += len(rows)
        out['totalAmount'] = round(out['totalAmount'] + amount, 2)
    return out


def check(ctx):
    problems = []
    data = summary(ctx)
    if not data['rows']:
        problems.append('至少要填写一项采购清单')

    for item in LISTS:
        if not _has_quantity(item):
            continue          # 地点/科技树只登记条目，没有数量
        for row in _rows(ctx, item):
            if row['quantity'] <= 0:
                problems.append(f"{item['label']}：{row['item']} 的数量必须大于 0")
    return problems


def apply(ctx):
    """记录型合同：不改任何字段（库存、资金都不动）。"""
    return []
