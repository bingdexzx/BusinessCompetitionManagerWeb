"""合同/产业构建器的内置模板与批量粘贴解析（不依赖 tkinter，便于单测）。"""

from __future__ import annotations

import json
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
    {'id': 'materials', 'title': '原料多选', 'desc': '原料（LIST:materials，每行带数量）',
     'fields': [{'label': '原料清单', 'type': 'LIST', 'table': 'materials',
                 'itemLabel': '原料'}]},
    {'id': 'products', 'title': '产品多选', 'desc': '产品（LIST:products，每行带数量）',
     'fields': [{'label': '产品清单', 'type': 'LIST', 'table': 'products',
                 'itemLabel': '产品'}]},
    {'id': 'location', 'title': '地点', 'desc': '地点（REF:map_nodes）',
     'fields': [{'label': '地点', 'type': 'REF', 'table': 'map_nodes'}]},
    {'id': 'tech', 'title': '研发节点', 'desc': '科技节点（REF:tech_nodes，单选）',
     'fields': [{'label': '科技节点', 'type': 'REF', 'table': 'tech_nodes'}]},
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
    '示例：原料清单\t多选\tmaterials\t\t\n'
    '类型可写 数值/文本/开关/单选/多选；单选和多选在「基础表」写数据表名。'
)

_TYPE_ALIASES = {
    'NUMBER': 'NUMBER', '数值': 'NUMBER', '数字': 'NUMBER', '数': 'NUMBER',
    'TEXT': 'TEXT', '文本': 'TEXT', '字符串': 'TEXT',
    'BOOL': 'BOOL', 'BOOLEAN': 'BOOL', '开关': 'BOOL', '布尔': 'BOOL',
    'REF': 'REF', '引用': 'REF', '下拉': 'REF', '下拉引用': 'REF', '单选': 'REF',
    'LIST': 'LIST', '清单': 'LIST', '列表': 'LIST', '数组': 'LIST', 'ARRAY': 'LIST',
    '多选': 'LIST',
    'DICT': 'DICT', 'DICTIONARY': 'DICT', '字典': 'DICT', '对象': 'DICT', 'JSON': 'DICT',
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
            if kit in ('DICT', 'LIST'):
                try:
                    field['default'] = json.loads(default_text)
                except ValueError:
                    errors.append(f'第 {line_no} 行：默认值不是合法 JSON')
            else:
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
        elif table:
            errors.append(f'第 {line_no} 行：「{label}」是{kit}，不用写基础表（已忽略）')
        if kit not in ('REF', 'LIST'):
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
            def _replace(match, item=item):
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
