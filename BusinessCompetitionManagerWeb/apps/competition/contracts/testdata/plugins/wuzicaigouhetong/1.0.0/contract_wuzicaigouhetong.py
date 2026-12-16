"""合同类型：物资采购合同（2026-11）。

**记录型**合同：按清单登记要采购的物资，只校验清单完整与引用合法，
**落账不改库存、不动资金**（``apply`` 返回空效果），用于把采购意向/结算凭据落进账本。

输入口径：``LIST:<表>`` 多选输入每行固定为
``{'id', 'name', 'quantity', 'data'}``（``data`` 由引擎按当前数据解析），
插件自行遍历、取数并聚合。

``summary(ctx)['totalAmount']`` 给出按基础数据价格估算的合计金额。
"""

CONTRACT_KEY = 'wuzicaigouhetong'
CONTRACT_NAME = '物资采购合同'

PARTY_ROLES = [{'role': '买方', 'label': '买方'}, {'role': '卖方', 'label': '卖方'}]

# (清单键, 行项目名, 引用表)
LISTS = [
    {'key': '原料清单', 'label': '原料清单', 'itemLabel': '原料', 'table': 'materials',
     },
    {'key': '零件清单', 'label': '零件清单', 'itemLabel': '零件', 'table': 'parts',
     },
    {'key': '产品清单', 'label': '产品清单', 'itemLabel': '产品', 'table': 'products',
     },
    {'key': '地点清单', 'label': '地点清单', 'itemLabel': '地点', 'table': 'map_nodes',
     },
    {'key': '燃料清单', 'label': '燃料清单', 'itemLabel': '燃料', 'table': 'fuels',
     },
    {'key': '科技树清单', 'label': '科技树清单', 'itemLabel': '科技树', 'table': 'tech_nodes',
     },
    {'key': '基建清单', 'label': '基建清单', 'itemLabel': '基建', 'table': 'infrastructures',
     },
    {'key': '仓库清单', 'label': '仓库清单', 'itemLabel': '仓库', 'table': 'warehouses',
     },
    {'key': '生产线清单', 'label': '生产线清单', 'itemLabel': '生产线', 'table': 'production_lines',
     },
]

INPUT_SCHEMA = [
    {
        'key': item['key'],
        'label': item['label'],
        'type': f"LIST:{item['table']}",
        'itemLabel': item['itemLabel'],
        'optional': True,       # 选填：只买一类物资时不用填其它清单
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


def _rows(ctx, item):
    """读一张清单：ctx.input_list 已带 id/name/quantity/data，按顺序构造内部行。"""
    rows = []
    for row in ctx.input_list(item['key']) or []:
        name = str(row.get('name') or '').strip()
        if not name:
            continue
        rows.append({
            'id': row.get('id'),
            'item': name,
            'quantity': _num(row.get('quantity'), 1.0),
            'data': row.get('data') or {},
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


def unit_price(ctx, item, row):
    """条目单价：优先用输入行里的实时 data，原料按地点均价；无价格字段返回 0。"""
    table = item['table']
    name = row['item']
    if table == 'materials':
        price = ctx.price(name)
        return 0.0 if price is None else float(price)
    field = PRICE_FIELDS.get(table)
    if not field:
        return 0.0
    value = (row.get('data') or {}).get(field)
    if value is None:
        value = (ctx.item(table, name) or {}).get(field)
    return 0.0 if value is None else float(value)


def summary(ctx):
    """各清单行数、按基础数据价估算的金额，以及合计（只读，供 check/界面使用）。"""
    out = {'lists': {}, 'rows': 0, 'totalAmount': 0.0}
    for item in LISTS:
        rows = _rows(ctx, item)
        amount = round(sum(unit_price(ctx, item, row) * row['quantity']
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
        for row in _rows(ctx, item):
            if row['quantity'] <= 0:
                problems.append(f"{item['label']}：{row['item']} 的数量必须大于 0")
    return problems


def apply(ctx):
    """记录型合同：不改任何字段（库存、资金都不动）。"""
    return []
