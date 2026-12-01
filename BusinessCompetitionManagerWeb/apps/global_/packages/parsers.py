"""比赛包表格解析：支持 xlsx（openpyxl）与 csv。

第 1 行表头，列名大小写不敏感；空行跳过；列名映射与校验由 importer 负责。
"""

import csv

from pathlib import Path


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
        return headers, [dict(zip(headers, r, strict=False)) for r in rows[1:] if any(c.strip() for c in r)]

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
