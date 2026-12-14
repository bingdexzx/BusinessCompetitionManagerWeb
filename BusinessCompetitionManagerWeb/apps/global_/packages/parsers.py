"""比赛包表格解析：支持 xlsx（openpyxl）与 csv。

第 1 行表头，列名大小写不敏感；空行跳过；列名映射与校验由 importer 负责。
"""

import csv

import zipfile

from pathlib import Path

from django.conf import settings


def ensure_xlsx_limits(path) -> None:
    """先看 xlsx 内部 zip 的条目数/解压后体积，防止 openpyxl 展开压缩炸弹。"""
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise ValueError(f'表格无法读取：{exc}') from exc
    if len(members) > settings.PACKAGE_MAX_FILES:
        raise ValueError(f'xlsx 内部文件过多（> {settings.PACKAGE_MAX_FILES}）')
    total = sum(max(0, member.file_size) for member in members)
    if total > settings.PACKAGE_MAX_UNCOMPRESSED_BYTES:
        raise ValueError('xlsx 解压后体积过大（疑似压缩炸弹）')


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
    ensure_xlsx_limits(path)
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
