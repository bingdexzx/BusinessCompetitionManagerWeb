"""比赛包表格解析（《比赛包格式规范》§5–§7）。

- 支持 xlsx（openpyxl）与 csv；第 1 行表头，列名大小写不敏感；
- 标准列 → 模型字段；**扩展列**原样入 meta JSON 并报警告；
- 校验：必填列、code 唯一、REF 引用、JSON 列可解析。
"""

import csv
import json

from pathlib import Path


# ---------------------------------------------------------------- 表格规格

# sheet 列名 → 模型字段名；未列出的列 = 扩展列 → meta
# ---------------------------------------------------------------- 读取


def read_table(path):
    """读取 xlsx/csv 第一个（或指定）工作表，返回 (headers, rows[dict])。"""
    path = Path(path)
    if path.suffix.lower() == '.csv':
        with open(path, 'r', encoding='utf-8-sig', newline='') as f:
            reader = csv.reader(f)
            rows = list(reader)
        if not rows:
            return [], []
        headers = [str(h).strip() for h in rows[0]]
        return headers, [dict(zip(headers, r)) for r in rows[1:] if any(c.strip() for c in r)]

    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        return [], []
    headers = [str(h).strip() if h is not None else '' for h in rows[0]]
    out = []
    for raw in rows[1:]:
        if all(c is None or str(c).strip() == '' for c in raw):
            continue
        out.append({headers[i]: ('' if i >= len(raw) or raw[i] is None else raw[i])
                    for i in range(len(headers)) if headers[i]})
    return headers, out
