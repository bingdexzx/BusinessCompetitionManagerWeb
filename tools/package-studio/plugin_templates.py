"""合同/产业构建器的内置模板与批量粘贴解析（不依赖 tkinter，便于单测）。"""

from __future__ import annotations

import re

# ---------------------------------------------------------------- 产业字段模板包

INDUSTRY_PACKS: list[dict] = [
    {
        'id': 'finance',
        'title': '基础财务字段',
        'desc': '现金、收入、成本、利润、税收（利润与税收自带公式）',
        'fields': [
            {'name': '现金', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '成本', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利润', 'type': 'NUMBER', 'table': 'finance',
             'formula': '{{收入}} - {{成本}}'},
            {'name': '税收', 'type': 'NUMBER', 'table': 'finance',
             'formula': 'max({{利润}}, 0) * 0.25'},
        ],
    },
    {
        'id': 'entity',
        'title': '实体经营字段',
        'desc': '产能、产量、库存、员工、研发、市场覆盖、资质',
        'fields': [
            {'name': '产能', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '产量', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '库存', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '员工数', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '研发等级', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '市场覆盖', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '资质', 'type': 'TEXT', 'table': 'entity', 'default': ''},
        ],
    },
    {
        'id': 'manufacture',
        'title': '制造业典型组合',
        'desc': '财务 + 产能/库存/员工，含「单位成本」「产能利用率」公式',
        'fields': [
            {'name': '现金', 'type': 'NUMBER', 'table': 'finance', 'default': 100000},
            {'name': '收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '成本', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利润', 'type': 'NUMBER', 'table': 'finance',
             'formula': '{{收入}} - {{成本}}'},
            {'name': '产能', 'type': 'NUMBER', 'table': 'entity', 'default': 100},
            {'name': '产量', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '库存', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '员工数', 'type': 'NUMBER', 'table': 'entity', 'default': 10},
            {'name': '单位成本', 'type': 'NUMBER', 'table': 'finance',
             'formula': 'IF({{产量}} > 0, {{成本}} / {{产量}}, 0)'},
            {'name': '产能利用率', 'type': 'NUMBER', 'table': 'entity',
             'formula': 'IF({{产能}} > 0, {{产量}} / {{产能}}, 0)', 'group': '经营'},
        ],
    },
    {
        'id': 'retail',
        'title': '零售业典型组合',
        'desc': '财务 + 门店/客流量/客单价/库存周转',
        'fields': [
            {'name': '现金', 'type': 'NUMBER', 'table': 'finance', 'default': 100000},
            {'name': '收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '成本', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利润', 'type': 'NUMBER', 'table': 'finance',
             'formula': '{{收入}} - {{成本}}'},
            {'name': '门店数', 'type': 'NUMBER', 'table': 'entity', 'default': 1},
            {'name': '客流量', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '客单价', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '库存', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '单店收入', 'type': 'NUMBER', 'table': 'finance',
             'formula': 'IF({{门店数}} > 0, {{收入}} / {{门店数}}, 0)'},
        ],
    },
    {
        'id': 'agriculture',
        'title': '农业典型组合',
        'desc': '财务 + 土地/产量/亩产/库存',
        'fields': [
            {'name': '现金', 'type': 'NUMBER', 'table': 'finance', 'default': 100000},
            {'name': '收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '成本', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利润', 'type': 'NUMBER', 'table': 'finance',
             'formula': '{{收入}} - {{成本}}'},
            {'name': '土地面积', 'type': 'NUMBER', 'table': 'entity', 'default': 100},
            {'name': '产量', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '库存', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '亩产', 'type': 'NUMBER', 'table': 'entity',
             'formula': 'IF({{土地面积}} > 0, {{产量}} / {{土地面积}}, 0)'},
        ],
    },
    {
        'id': 'service',
        'title': '服务业典型组合',
        'desc': '财务 + 订单/服务能力/客户满意度',
        'fields': [
            {'name': '现金', 'type': 'NUMBER', 'table': 'finance', 'default': 100000},
            {'name': '收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '成本', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利润', 'type': 'NUMBER', 'table': 'finance',
             'formula': '{{收入}} - {{成本}}'},
            {'name': '订单数', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '服务能力', 'type': 'NUMBER', 'table': 'entity', 'default': 100},
            {'name': '客户满意度', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
        ],
    },
    {
        'id': 'finance_industry',
        'title': '金融业典型组合',
        'desc': '现金/贷款/利息收入/风险敞口',
        'fields': [
            {'name': '现金', 'type': 'NUMBER', 'table': 'finance', 'default': 1000000},
            {'name': '贷款余额', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利息收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '风险敞口', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '收入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '成本', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '利润', 'type': 'NUMBER', 'table': 'finance',
             'formula': '{{收入}} + {{利息收入}} - {{成本}}'},
        ],
    },
    {
        'id': 'tech',
        'title': '科技研发组合',
        'desc': '研发投入/研发等级/技术储备',
        'fields': [
            {'name': '研发投入', 'type': 'NUMBER', 'table': 'finance', 'default': 0},
            {'name': '研发等级', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '技术储备', 'type': 'NUMBER', 'table': 'entity', 'default': 0},
            {'name': '研发效率', 'type': 'NUMBER', 'table': 'entity',
             'formula': 'IF({{研发投入}} > 0, {{技术储备}} / {{研发投入}}, 0)'},
        ],
    },
]

# ---------------------------------------------------------------- 合同模板

CONTRACT_ROLE_PACKS: list[dict] = [
    {'id': 'two', 'title': '买卖双方', 'desc': '买方 / 卖方',
     'roles': [{'label': '买方'}, {'label': '卖方'}]},
    {'id': 'two_optional', 'title': '买卖双方 + 担保方', 'desc': '买方 / 卖方 / 担保方（可选）',
     'roles': [{'label': '买方'}, {'label': '卖方'},
               {'label': '担保方', 'optional': True}]},
    {'id': 'loan', 'title': '借贷三方', 'desc': '借款方 / 贷款方 / 担保方（可选）',
     'roles': [{'label': '借款方'}, {'label': '贷款方'},
               {'label': '担保方', 'optional': True}]},
    {'id': 'three', 'title': '甲乙丙三方', 'desc': '甲方 / 乙方 / 丙方',
     'roles': [{'label': '甲方'}, {'label': '乙方'}, {'label': '丙方'}]},
    {'id': 'gov', 'title': '公司与政府', 'desc': '公司 / 政府',
     'roles': [{'label': '公司'}, {'label': '政府'}]},
]

CONTRACT_INPUT_PACKS: list[dict] = [
    {'id': 'qty_price', 'title': '数量 + 单价', 'desc': '数量（≥1）、单价（≥0）',
     'fields': [{'label': '数量', 'type': 'NUMBER', 'min': 1},
                {'label': '单价', 'type': 'NUMBER', 'min': 0}]},
    {'id': 'amount', 'title': '金额', 'desc': '金额（≥0）',
     'fields': [{'label': '金额', 'type': 'NUMBER', 'min': 0}]},
    {'id': 'loan_terms', 'title': '贷款条件', 'desc': '金额、年利率（0-100）、期限（月，≥1）',
     'fields': [{'label': '金额', 'type': 'NUMBER', 'min': 0},
                {'label': '年利率', 'type': 'NUMBER', 'min': 0, 'max': 100},
                {'label': '期限', 'type': 'NUMBER', 'min': 1}]},
    {'id': 'materials', 'title': '原料清单', 'desc': '原料（LIST:materials，数量 ≥1）',
     'fields': [{'label': '原料清单', 'type': 'LIST', 'table': 'materials',
                 'itemLabel': '原料',
                 'fields': [{'key': 'quantity', 'label': '数量', 'min': 1}]}]},
    {'id': 'products', 'title': '产品清单', 'desc': '产品（LIST:products，数量 ≥1）',
     'fields': [{'label': '产品清单', 'type': 'LIST', 'table': 'products',
                 'itemLabel': '产品',
                 'fields': [{'key': 'quantity', 'label': '数量', 'min': 1}]}]},
    {'id': 'location', 'title': '地点', 'desc': '地点（REF:map_nodes）',
     'fields': [{'label': '地点', 'type': 'REF', 'table': 'map_nodes'}]},
    {'id': 'tech', 'title': '研发节点', 'desc': '科技节点（LIST:tech_nodes，无数量）',
     'fields': [{'label': '科技节点', 'type': 'LIST', 'table': 'tech_nodes',
                 'itemLabel': '科技'}]},
    {'id': 'staff', 'title': '招聘人数', 'desc': '人数（≥1）',
     'fields': [{'label': '人数', 'type': 'NUMBER', 'min': 1}]},
    {'id': 'delivery', 'title': '交付日期', 'desc': '交付日期（文本）',
     'fields': [{'label': '交付日期', 'type': 'TEXT'}]},
]

# ---------------------------------------------------------------- 粘贴解析

INDUSTRY_PASTE_HINT = (
    '每行一个字段，列之间用 Tab 分隔（从 Excel 直接复制即可）：\n'
    '名称\t类型\t数据表\t公式\t分组\t默认值\n'
    '示例：产能\t数值\t实体\t\t经营\t100\n'
    '类型可写 数值/文本/开关；数据表写 实体/财务；公式和分组可空。'
)
CONTRACT_PASTE_HINT = (
    '每行一个输入项，列之间用 Tab 分隔（从 Excel 直接复制即可）：\n'
    '名称\t类型\t基础表\t下限\t上限\n'
    '示例：数量\t数值\t\t1\t\n'
    '示例：原料清单\t清单\tmaterials\t1\t0\n'
    '类型可写 数值/文本/开关/下拉/清单；清单和下拉在「基础表」写表名。'
)

_TYPE_ALIASES = {
    'NUMBER': 'NUMBER', '数值': 'NUMBER', '数字': 'NUMBER', '数': 'NUMBER',
    'TEXT': 'TEXT', '文本': 'TEXT', '字符串': 'TEXT',
    'BOOL': 'BOOL', 'BOOLEAN': 'BOOL', '开关': 'BOOL', '布尔': 'BOOL',
    'REF': 'REF', '引用': 'REF', '下拉': 'REF', '下拉引用': 'REF',
    'LIST': 'LIST', '清单': 'LIST', '列表': 'LIST',
}
_TABLE_ALIASES = {
    'ENTITY': 'entity', '实体': 'entity', '实体信息': 'entity', '实体信息 entity': 'entity',
    'FINANCE': 'finance', '财务': 'finance', '财务报': 'finance', '报表': 'finance',
    '财务报表': 'finance', '财务报表 finance': 'finance',
}
_HEADER_WORDS = {'名称', '显示名', '字段名', 'name', '输入项', 'label', '字段'}


def _split_line(line: str) -> list[str]:
    if '\t' in line:
        return [cell.strip() for cell in line.split('\t')]
    if '|' in line:
        return [cell.strip() for cell in line.split('|')]
    return [cell.strip() for cell in re.split(r'\s{2,}', line.strip())]


def _looks_like_header(cells: list[str]) -> bool:
    if not cells:
        return False
    return any(word in cells[0].lower() for word in _HEADER_WORDS) and any(
        cells[i] in ('类型', '数据表', '公式', '分组', '基础表', '下限', '上限', '默认值')
        for i in range(1, len(cells)))


def _parse_type(text: str) -> tuple[str, str]:
    """返回 (kit 类型 NUMBER/TEXT/BOOL/REF/LIST, 显式表名或 '')。"""
    raw = (text or '').strip()
    table = ''
    if ':' in raw:
        head, _, suffix = raw.partition(':')
        raw, table = head.strip(), suffix.strip()
    kit = _TYPE_ALIASES.get(raw.upper(), '')
    return kit, table


def _parse_number(text: str):
    text = (text or '').strip()
    if not text:
        return None
    try:
        return float(text) if '.' in text else int(text)
    except ValueError:
        return None


def parse_pasted_industry(text: str) -> tuple[list[dict], list[str]]:
    """粘贴的产业字段 → (字段列表, 错误列表)。"""
    rows: list[dict] = []
    errors: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        cells = _split_line(line)
        if line_no == 1 and _looks_like_header(cells):
            continue
        if not cells[0]:
            errors.append(f'第 {line_no} 行：名称不能为空')
            continue
        name = cells[0]
        kit, explicit_table = _parse_type(cells[1] if len(cells) > 1 else '')
        if not kit:
            kit = 'NUMBER'
        table = explicit_table or (cells[2] if len(cells) > 2 else '')
        table = _TABLE_ALIASES.get(table.strip().upper(), table.strip().lower()) or 'entity'
        if table not in ('entity', 'finance'):
            errors.append(f'第 {line_no} 行：数据表「{table}」不认识（写 实体/财务）')
            table = 'entity'
        field = {'name': name, 'type': kit, 'table': table}
        formula = cells[3].strip() if len(cells) > 3 else ''
        if formula:
            field['formula'] = formula
        group = cells[4].strip() if len(cells) > 4 else ''
        if group:
            field['group'] = group
        default_text = cells[5].strip() if len(cells) > 5 else ''
        if default_text:
            default = _parse_number(default_text)
            if default is None:
                default = default_text
            field['default'] = default
        rows.append(field)
    return rows, errors


def parse_pasted_contract(text: str) -> tuple[list[dict], list[str]]:
    """粘贴的合同输入项 → (输入项列表, 错误列表)。"""
    rows: list[dict] = []
    errors: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        cells = _split_line(line)
        if line_no == 1 and _looks_like_header(cells):
            continue
        if not cells[0]:
            errors.append(f'第 {line_no} 行：名称不能为空')
            continue
        label = cells[0]
        kit, explicit_table = _parse_type(cells[1] if len(cells) > 1 else '')
        if not kit:
            kit = 'NUMBER'
        table = explicit_table or (cells[2] if len(cells) > 2 else '')
        table = table.strip()
        field: dict = {'label': label, 'type': kit}
        if kit in ('REF', 'LIST'):
            if not table:
                errors.append(f'第 {line_no} 行：「{label}」是{kit}，但没写基础表')
                continue
            field['table'] = table
            if kit == 'LIST':
                field['itemLabel'] = label.replace('清单', '') or label
                field['fields'] = [{'key': 'quantity', 'label': '数量', 'min': 1}]
        elif table:
            errors.append(f'第 {line_no} 行：「{label}」是{kit}，不用写基础表（已忽略）')
        low = _parse_number(cells[3] if len(cells) > 3 else '')
        high = _parse_number(cells[4] if len(cells) > 4 else '')
        if low is not None:
            field['min'] = low
        if high is not None:
            field['max'] = high
        rows.append(field)
    return rows, errors


def resolve_industry_formulas(fields: list[dict], all_fields: list[dict]) -> tuple[list[dict], list[str]]:
    """把公式里的显示名换成字段 key（模板占位符 ``{{名称}}``、``{名称}`` 或直接写名称都支持）。"""
    by_name = {str(field.get('name') or ''): field.get('key')
               for field in all_fields if field.get('name') and field.get('key')}
    problems: list[str] = []
    resolved: list[dict] = []
    for field in fields:
        item = dict(field)
        formula = str(item.get('formula') or '').strip()
        if formula:
            def _replace(match):
                label = match.group(1).strip()
                key = by_name.get(label)
                if not key:
                    problems.append(f'{item.get("name")} 的公式引用了不存在的字段「{label}」')
                    return '0'
                return str(key)

            formula = re.sub(r'\{\{([^{}]+)\}\}', _replace, formula)
            formula = re.sub(r'\{([^{}]+)\}', _replace, formula)
            # 直接写中文显示名（粘贴 Excel 时最常见）
            for label in sorted(by_name, key=len, reverse=True):
                formula = re.sub(
                    r'(?<![0-9A-Za-z_])' + re.escape(label) + r'(?![0-9A-Za-z_])',
                    str(by_name[label]), formula)
            item['formula'] = formula
        resolved.append(item)
    return resolved, problems


# ---------------------------------------------------------------- 输入项预设输出字段
#
# 旧引擎合同类型可视化编辑器里，每个输入项节点都带一组固定「输出节点」：
# 数值/文本/开关输出本身；下拉输出条目名称与衍生信息；清单输出条目列表 + 聚合值
# （MATERIAL_TOTAL_QTY / INFRA_PRICE / TECH_RESEARCH_COST …，名字沿用旧引擎常量）。
# 这里按输入项类型给出预设；``expr`` 是可生成代码的取值表达式，``kind='todo'`` 的
# 只作注释提示（旧引擎语义/参数还不确定的，例如原料区域价、载具载货上限）。

LIST_TABLE_LABELS = {
    'materials': '原料',
    'parts': '零件',
    'products': '产品',
    'fuels': '燃料',
    'vehicles': '载具',
    'warehouses': '仓库',
    'production_lines': '生产线',
    'infrastructures': '基建',
    'tech_nodes': '科技',
    'map_nodes': '地点',
    'cities': '城市',
    'regions': '区域',
    'companies': '公司',
}

# ctx.item() 支持的 12 张表（regions 不在其中，不能取条目字段）
CTX_ITEM_TABLES = {
    'materials', 'parts', 'products', 'map_nodes', 'cities', 'vehicles',
    'companies', 'fuels', 'tech_nodes', 'infrastructures', 'warehouses',
    'production_lines',
}

# 清单 → 条目列表输出名（沿用旧引擎单数前缀）
LIST_ITEMS_NAMES = {
    'materials': 'MATERIAL_ITEMS',
    'parts': 'PART_ITEMS',
    'products': 'PRODUCT_ITEMS',
    'fuels': 'FUEL_ITEMS',
    'vehicles': 'VEHICLE_ITEMS',
    'warehouses': 'WAREHOUSE_ITEMS',
    'production_lines': 'PRODUCTION_LINE_ITEMS',
    'infrastructures': 'INFRA_ITEMS',
    'tech_nodes': 'TECH_ITEMS',
    'map_nodes': 'MAP_NODE_ITEMS',
    'cities': 'CITY_ITEMS',
    'regions': 'REGION_ITEMS',
    'companies': 'COMPANY_ITEMS',
}

# 清单 → 数量合计用的旧引擎输出名
LIST_TOTAL_QTY_NAMES = {
    'materials': 'MATERIAL_TOTAL_QTY',
    'parts': 'PART_TOTAL_QTY',
    'products': 'PRODUCT_TOTAL_QTY',
    'fuels': 'FUEL_TOTAL_QTY',
    'infrastructures': 'INFRA_TOTAL_QTY',
}

# 清单 → 额外「能直接算」的聚合输出：名字 → (说明, 表达式模板)
#   {rows} = ctx.input_list(键) 的变量名；表达式只使用契约 API。
LIST_COMPUTED = {
    'fuels': [
        ('FUEL_TOTAL_PRICE', '燃料总价（单价 price_per_liter × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('fuels', row.get('item')) or {}).get('price_per_liter')) "
         "for row in {rows})"),
    ],
    'vehicles': [
        ('VEHICLE_TOTAL_PRICE', '载具总价（price × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('vehicles', row.get('item')) or {}).get('price')) "
         "for row in {rows})"),
    ],
    'warehouses': [
        ('WAREHOUSE_TOTAL_PRICE', '仓库总价（price × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('warehouses', row.get('item')) or {}).get('price')) "
         "for row in {rows})"),
        ('WAREHOUSE_STORAGE', '仓储容量合计（capacity × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('warehouses', row.get('item')) or {}).get('capacity')) "
         "for row in {rows})"),
    ],
    'production_lines': [
        ('PRODUCTION_LINE_PRICE', '生产线总价（price × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('production_lines', row.get('item')) or {}).get('price')) "
         "for row in {rows})"),
        ('PRODUCTION_LINE_LABOR', '用工总数（labor_count × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('production_lines', row.get('item')) or {}).get('labor_count')) "
         "for row in {rows})"),
        ('PRODUCTION_LINE_CAPACITY', '产能（max_per_year × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('production_lines', row.get('item')) or {}).get('max_per_year')) "
         "for row in {rows})"),
    ],
    'infrastructures': [
        ('INFRA_PRICE', '基建总价（price × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('infrastructures', row.get('item')) or {}).get('price')) "
         "for row in {rows})"),
        ('INFRA_ACTIVATION_PRICE', '激活价合计（activation_price × 数量）',
         "sum(ctx.number(row.get('quantity')) * ctx.number("
         "(ctx.item('infrastructures', row.get('item')) or {}).get('activation_price')) "
         "for row in {rows})"),
    ],
    'tech_nodes': [
        ('TECH_RESEARCH_COST', '研发成本合计（research_cost 求和）',
         "sum(ctx.number((ctx.item('tech_nodes', row.get('item')) or {})"
         ".get('research_cost')) for row in {rows})"),
        ('TECH_PREREQUISITES', '前置科技（全部条目前置去重）',
         "sorted({name for row in {rows} for name in ("
         "(ctx.item('tech_nodes', row.get('item')) or {})"
         ".get('prerequisites') or [])})"),
    ],
    'map_nodes': [
        ('MAP_NODE_REGIONS', '地点 → 区域',
         "{row.get('item'): ctx.node_region(row.get('item')) for row in {rows}}"),
        ('MAP_NODE_CITIES', '地点 → 城市',
         "{row.get('item'): ctx.node_city(row.get('item')) for row in {rows}}"),
    ],
    'cities': [
        ('CITY_REGIONS', '城市 → 区域',
         "{row.get('item'): ctx.node_region(row.get('item')) for row in {rows}}"),
    ],
}

# 旧引擎有、但新引擎语义/参数还不确定 → 只生成 TODO 注释
LIST_TODO = {
    'materials': [
        ('MATERIAL_CARBON', '碳排放，用 ctx.item(\'materials\', 原料名) 里的碳排系数计算'),
    ],
    'parts': [
        ('PART_MATERIALS', '零件用到的原料配比，用 ctx.item(\'parts\', 零件名)["materials"]'),
        ('PART_MATERIAL_TOTAL_QTY', '按配比折算的原料总量'),
        ('PART_TECH_NODES', '零件前置科技，用 ctx.item(\'parts\', 零件名) 查科技需求'),
    ],
    'products': [
        ('PRODUCT_PARTS', '产品用到的零件配比，用 ctx.item(\'products\', 产品名)["parts"]'),
        ('PRODUCT_PARTS_TOTAL_QTY', '按配比折算的零件总量'),
        ('PRODUCT_TECH_NODES', '产品前置科技，用 ctx.item(\'products\', 产品名) 查科技需求'),
    ],
    'vehicles': [
        ('VEHICLE_MATERIAL_CARGO', '原料载货上限（按载具字段累计）'),
        ('VEHICLE_PART_CARGO', '零件载货上限（按载具字段累计）'),
        ('VEHICLE_PRODUCT_CARGO', '产品载货上限（按载具字段累计）'),
        ('VEHICLE_FUEL_PER_KM', '每公里油耗（按载具字段累计）'),
        ('VEHICLE_CARBON', '碳排放（按油耗与碳排系数计算）'),
    ],
    'infrastructures': [
        ('INFRA_FOOTPRINT', '占地合计（footprint × 数量）'),
        ('INFRA_EMPLOYMENT', '就业加成合计（employment_rate_bonus × 数量）'),
        ('INFRA_POPULATION', '人口加成合计（population_bonus × 数量）'),
        ('INFRA_HIGHQUALITY', '高质量人口加成合计（high_quality_population_bonus × 数量）'),
        ('INFRA_HAPPINESS', '幸福度加成合计（happiness_index_bonus × 数量）'),
        ('INFRA_INCOME', '人均收入加成合计（per_capita_income_bonus × 数量）'),
        ('INFRA_CARBON', '碳减排合计（carbon_reduction_bonus × 数量）'),
    ],
}


def _safe_ident(text: str) -> str:
    return re.sub(r'\W', '_', str(text or '')) or 'input'


def resolve_output_names(fields: list[dict],
                         material_region: dict | None = None) -> list[list[dict]]:
    """按输入项顺序给输出字段分配唯一名字（同名时追加输入项 key）。

    旧引擎每个输入节点各自有 ``MATERIAL_TOTAL_QTY`` 这类输出；同一份合同里放两个
    原料清单时，生成的 ``input_outputs()`` 里第二个会自动变成
    ``MATERIAL_TOTAL_QTY_YUANLIAO2``，不会互相覆盖。
    """
    used: set[str] = set()
    result: list[list[dict]] = []
    for field in fields:
        key = str(field.get('key') or '')
        suffix = safe_ident(key).upper() or 'INPUT'
        outputs: list[dict] = []
        for output in input_output_presets(field, fields, material_region):
            name = str(output['name'])
            if name in used:
                candidate = f'{name}_{suffix}'
                number = 2
                while candidate in used:
                    candidate = f'{name}_{suffix}_{number}'
                    number += 1
                name = candidate
            used.add(name)
            item = dict(output)
            item['name'] = name
            outputs.append(item)
        result.append(outputs)
    return result


def safe_ident(text: str) -> str:
    """把任意文本变成合法 Python 标识符片段（用于生成变量名）。"""
    return _safe_ident(text)


def _location_input_key(fields: list[dict], exclude_key: str = '') -> tuple[str, str, bool] | None:
    """找合同里用来取区域的地点输入项：优先单节点下拉，其次地点清单，最后按名称猜。

    返回 ``(key, 显示名, 是否清单)``；找不到返回 ``None``。
    """
    fallback: tuple[str, str, bool] | None = None
    for field in fields or []:
        key = str(field.get('key') or '')
        if not key or key == exclude_key:
            continue
        typ = str(field.get('type') or '').upper()
        label = str(field.get('label') or key)
        if typ in ('REF:MAP_NODES', 'REF:CITIES'):
            return key, label, False
        if typ in ('LIST:MAP_NODES', 'LIST:CITIES'):
            fallback = fallback or (key, label, True)
            continue
        if typ in ('REF', 'LIST') and any(
                word in label for word in ('地点', '城市', '交货', '选址')):
            fallback = fallback or (key, label, typ.startswith('LIST'))
    return fallback


def _party_region_parts(key: str, material_region: dict | None):
    """参与方字段 → 区域：返回 (前置代码行, 区域变量名) 或 None。"""
    if not material_region:
        return None
    party = str(material_region.get('party') or '').strip()
    field_key = str(material_region.get('field') or '').strip()
    if not party or not field_key:
        return None
    var = f'_material_region_{safe_ident(key)}'
    prelude = [f"{var} = _material_region_of_value(ctx, ctx.company_field({party!r}, {field_key!r}, ''))"]
    return prelude, var


def input_output_presets(field: dict, all_fields: list[dict] | None = None,
                         material_region: dict | None = None) -> list[dict]:
    """某个输入项（按类型/key/table）的预设输出字段。

    返回 ``[{name, label, note, expr, kind}]``：
    - ``kind='value'``：``expr`` 可直接生成代码取值；
    - ``kind='todo'``：只在注释里提示（旧引擎有、当前语义待定）。
    """
    kind = str(field.get('type') or 'NUMBER').upper()
    key = str(field.get('key') or '')
    label = str(field.get('label') or key)
    table = kind.split(':', 1)[1].lower() if ':' in kind else ''
    outputs: list[dict] = []

    if kind.startswith('REF:'):
        outputs.append({'name': key, 'label': f'{label}（条目名）',
                        'note': '可搜索下拉里选中的条目名', 'kind': 'value',
                        'expr': f"ctx.input_text({key!r})"})
        if table == 'map_nodes':
            outputs += [
                {'name': f'{key}_REGION', 'label': f'{label}所在区域', 'kind': 'value',
                 'note': '节点 → 区域名',
                 'expr': f"ctx.node_region(ctx.input_text({key!r}))"},
                {'name': f'{key}_CITY', 'label': f'{label}所在城市', 'kind': 'value',
                 'note': '节点 → 城市名',
                 'expr': f"ctx.node_city(ctx.input_text({key!r}))"},
            ]
        elif table == 'tech_nodes':
            outputs += [
                {'name': f'{key}_RESEARCH_COST', 'label': f'{label}研发成本',
                 'kind': 'value', 'note': '科技节点的 research_cost',
                 'expr': "ctx.number((ctx.item('tech_nodes', "
                         f"ctx.input_text({key!r})) or {{}}).get('research_cost'))"},
                {'name': f'{key}_PREREQUISITES', 'label': f'{label}前置科技',
                 'kind': 'value', 'note': '科技节点的 prerequisites 列表',
                 'expr': "(ctx.item('tech_nodes', "
                         f"ctx.input_text({key!r})) or {{}}).get('prerequisites', [])"},
            ]
        elif table in CTX_ITEM_TABLES:
            outputs.append({
                'name': f'{key}_ITEM', 'label': f'{label}条目信息', 'kind': 'value',
                'note': f'ctx.item(\'{table}\', 名称)：条目全部字段（价格/容量/配比…）',
                'expr': f"ctx.item('{table}', ctx.input_text({key!r}))"})
        return outputs

    if kind.startswith('LIST:'):
        rows = _safe_ident(f'_rows_{key}')
        items_name = LIST_ITEMS_NAMES.get(table) or f'{_safe_ident(table).upper()}_ITEMS'
        outputs.append({'name': items_name, 'label': f'{label}条目列表',
                        'kind': 'value', 'note': '每行选中的条目名',
                        'expr': f"[row.get('item') for row in {rows}]"})
        total_name = LIST_TOTAL_QTY_NAMES.get(table)
        if total_name:
            outputs.append({'name': total_name, 'label': f'{label}数量合计',
                            'kind': 'value', 'note': '各行 quantity 求和',
                            'expr': f"sum(ctx.number(row.get('quantity')) "
                                    f"for row in {rows})"})
        for name, note, expr in LIST_COMPUTED.get(table, []):
            outputs.append({'name': name, 'label': note.split('（')[0],
                            'kind': 'value', 'note': note,
                            'expr': expr.replace('{rows}', rows)})
        if table == 'materials':
            party_region = _party_region_parts(key, material_region)
            location = _location_input_key(all_fields or [], key)
            if party_region:
                prelude, region_var = party_region
                party = str(material_region.get('party'))
                field_key = str(material_region.get('field'))
                note = (f'总价 = Σ数量 × 区域单价（区域取参与方「{party}」字段 '
                        f'「{field_key}」的值；空值/映射不到时按全国均价）')
                price_expr = (f"sum(ctx.number(row.get('quantity')) * "
                              f"ctx.number(ctx.price(row.get('item'), {region_var}, 0)) "
                              f"for row in {rows})")
                outputs.append({'name': 'MATERIAL_PRICE', 'label': '原料清单总价',
                                'kind': 'value', 'note': note, 'expr': price_expr,
                                'prelude': prelude})
            elif location:
                loc_key, loc_label, is_list = location
                if is_list:
                    region_expr = (f"ctx.node_region((ctx.input_list({loc_key!r})"
                                   f" or [{{}}])[0].get('item'))")
                else:
                    region_expr = f"ctx.node_region(ctx.input_text({loc_key!r}))"
                note = (f'总价 = Σ数量 × 区域单价（区域取「{loc_label}」所在区域；'
                        '映射不到时按全国均价）')
                price_expr = (f"sum(ctx.number(row.get('quantity')) * "
                              f"ctx.number(ctx.price(row.get('item'), {region_expr}, 0)) "
                              f"for row in {rows})")
            else:
                note = ('总价 = Σ数量 × 全国均价（没指定参与方字段、也没有地点输入项；'
                        '在上方选一个参与方字段可按区域精确算价）')
                price_expr = (f"sum(ctx.number(row.get('quantity')) * "
                              f"ctx.number(ctx.price(row.get('item'), default=0)) "
                              f"for row in {rows})")
            if not party_region:
                outputs.append({'name': 'MATERIAL_PRICE', 'label': '原料清单总价',
                                'kind': 'value', 'note': note, 'expr': price_expr})
        for name, note in LIST_TODO.get(table, []):
            outputs.append({'name': name, 'label': note.split('（')[0],
                            'kind': 'todo', 'note': note, 'expr': ''})
        return outputs

    if kind in ('BOOLEAN', 'BOOL'):
        return [{'name': key, 'label': f'{label}（开关）', 'kind': 'value',
                 'note': '布尔值', 'expr': f"ctx.input_bool({key!r})"}]
    if kind == 'TEXT':
        return [{'name': key, 'label': f'{label}（文本）', 'kind': 'value',
                 'note': '文本值', 'expr': f"ctx.input_text({key!r})"}]
    return [{'name': key, 'label': f'{label}（数值）', 'kind': 'value',
             'note': '数值', 'expr': f"ctx.input_number({key!r})"}]
