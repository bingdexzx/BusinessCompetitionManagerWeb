"""合同类型：原料采购合同（2026-11 新增）。

买方按「原料清单」向卖方采购原料：货款（数量 × 单价合计）从买方银行账户转给卖方，
原料库存同时从卖方划到买方。库存字段是字典（原料名 → 数量）。

约定：
- 库存字段 `yuanliaokucun`、资金字段 `yinhangzhanghu` 由产业插件定义；
- 输入 `原料清单` 为 LIST:materials，引擎注入的每行是
  `{'id', 'name', 'quantity', 'data'}`；插件自己按数量与当前参考价聚合；
- 单价不是输入字段，`check/apply` 使用 `ctx.price(原料名)` 的全国参考价；
- 库存不足 / 资金不足都在 check 阶段拦下，提交前就能看到问题。

查价（2026-11 新增）：
- `query_price(ctx, 原料名, 地区)`：按原料名 + 地区查参考价（留空地区 → 全国均价）；
- `query_price_map(ctx, 原料名)`：该原料各地区参考价 `{地区: 价格}`；
- `fill_unit_price(ctx, 行列表, 地区)`：只给单价为 0 的行补参考价。
价格来自原料表「按地点价格」，由引擎折算到区域后注入 `ctx.price`。
"""

CONTRACT_KEY = 'yuancailiaocaigouhetong'
CONTRACT_NAME = '原料采购合同'

PARTY_ROLES = [{'role': '买方', 'label': '买方'}, {'role': '卖方', 'label': '卖方'}]

INPUT_SCHEMA = [
    {
        'key': '原料清单',
        'label': '原料清单',
        'type': 'LIST:materials',
        'itemLabel': '原料',
        'minItems': 1,
    },
]

STOCK_FIELD = 'yuanliaokucun'
CASH_FIELD = 'yinhangzhanghu'


def _num(value, default=0.0):
    """宽松数字转换：库存/资金可能是字符串（导入数据）。"""
    if isinstance(value, bool):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _stock(raw):
    """库存字典归一：{'铁': '10'} → {'铁': 10.0}，过滤空值。"""
    stock = {}
    if isinstance(raw, dict):
        for name, qty in raw.items():
            name = str(name or '').strip()
            if name:
                stock[name] = _num(qty)
    return stock


def _rows(ctx):
    rows = []
    for row in ctx.input_list('原料清单') or []:
        item = str(row.get('name') or '').strip()
        if not item:
            continue
        price = query_price(ctx, item)
        rows.append({
            'id': row.get('id'),
            'item': item,
            'quantity': _num(row.get('quantity')),
            'unitPrice': round(price, 4) if price is not None else 0.0,
            'data': row.get('data') or {},
        })
    return rows


def total_amount(rows):
    """清单合计金额（按分取整，避免浮点尾巴）。"""
    return round(sum(row['quantity'] * row['unitPrice'] for row in rows), 2)


def query_price(ctx, material, region=''):
    """按「原料名称 + 地区」查询参考价格；查不到返回 None。

    - ``material``：原料名（原料表里的名称，如 ``'铁'``）；
    - ``region``：地区名（地图节点的「所属区域」，如 ``'松平区域'``）。留空则返回该原料
      各地区价格的算术平均（全国参考价）；
    - 价格来源：原料表的「按地点价格」（城市点位价 → 所在区域，同区域多城市取均价），
      由合同引擎注入 ``ctx.price``，插件不碰数据库。
    """
    name = str(material or '').strip()
    if not name:
        return None
    target_region = str(region or '').strip()
    if target_region:
        return ctx.price(name, target_region)
    return ctx.price(name)


def query_price_map(ctx, material):
    """按原料名称取各地区参考价 ``{地区: 价格}``（该原料没有价格时返回空字典）。"""
    return ctx.prices(str(material or '').strip())


def fill_unit_price(ctx, rows, region=''):
    """给缺价（单价为 0）的清单行补参考价；返回补上的行数，原行就地修改。

    只补 ``unitPrice <= 0`` 的行，已有单价一律不动；地区留空时按全国参考价补。
    """
    filled = 0
    for row in rows:
        if row['unitPrice'] > 0:
            continue
        price = query_price(ctx, row['item'], region)
        if price is None or price <= 0:
            continue
        row['unitPrice'] = round(price, 4)
        filled += 1
    return filled


def check(ctx):
    problems = []
    rows = _rows(ctx)
    if not rows:
        return ['原料清单为空']

    seller_stock = _stock(ctx.company_field('卖方', STOCK_FIELD, {}))
    for row in rows:
        have = seller_stock.get(row['item'], 0.0)
        if have < row['quantity']:
            problems.append(
                f"卖方原料库存不足：{row['item']} 需要 {row['quantity']:g}，仅有 {have:g}")

    cash = _num(ctx.company_field('买方', CASH_FIELD, 0))
    amount = total_amount(rows)
    if cash < amount:
        problems.append(f'买方银行账户资金不足：需支付 {amount:g}，当前 {cash:g}')
    return problems


def apply(ctx):
    rows = _rows(ctx)
    amount = total_amount(rows)

    seller_stock = _stock(ctx.company_field('卖方', STOCK_FIELD, {}))
    buyer_stock = _stock(ctx.company_field('买方', STOCK_FIELD, {}))
    for row in rows:
        seller_stock[row['item']] = round(seller_stock.get(row['item'], 0.0) - row['quantity'], 4)
        buyer_stock[row['item']] = round(buyer_stock.get(row['item'], 0.0) + row['quantity'], 4)
        if seller_stock[row['item']] <= 0:
            seller_stock.pop(row['item'], None)

    return [
        Effect.set('卖方', STOCK_FIELD, seller_stock),
        Effect.set('买方', STOCK_FIELD, buyer_stock),
        Effect.sub('买方', CASH_FIELD, amount),
        Effect.add('卖方', CASH_FIELD, amount),
    ]
