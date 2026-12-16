"""CSV / XLSX 导入动态数据：按表头匹配字段，缺少的字段可选择自动创建并推断类型。"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime

from . import dataschema as svc
from .models import DataModelType

MAX_IMPORT_ROWS = 5000
NAME_HEADERS = {'name', '名称', '名字'}
CODE_HEADERS = {'code', '编码', '编号'}


def _read_rows(file_name: str, content: bytes) -> list[list]:
    name = (file_name or '').lower()
    if name.endswith('.csv'):
        try:
            text = content.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = content.decode('gb18030')
            except UnicodeDecodeError:
                raise svc.DataSchemaError('CSV 文件编码无法识别，请使用 UTF-8 或 GBK') from None
        return [row for row in csv.reader(io.StringIO(text))]
    if name.endswith('.xlsx'):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise svc.DataSchemaError('服务端未安装 openpyxl，不能读取 xlsx') from None
        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise svc.DataSchemaError('xlsx 文件无法读取') from None
        try:
            sheet = workbook.active
            return [list(row) for row in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
    raise svc.DataSchemaError('仅支持 .csv 或 .xlsx 文件')


def _cell_text(value) -> str:
    if value is None:
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()


def _parse_int(text: str):
    if text.strip() != text or not text:
        raise ValueError
    if text.lstrip('-').startswith('0') and text not in ('0',) and not text.startswith('-0.'):
        # 前导 0 的编码不推断为数字
        if len(text.lstrip('-')) > 1:
            raise ValueError
    return int(text)


def _parse_number(text: str):
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise ValueError
    if value != value or value in (float('inf'), float('-inf')):
        raise ValueError
    return value


def _looks_bool(text: str) -> bool:
    return text.lower() in ('true', 'false', '是', '否')


def _parse_date(text: str):
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValueError
    return True


def _infer_type(values: list) -> str:
    non_empty = [v for v in values if not (v is None or str(v).strip() == '')]
    if not non_empty:
        return 'TEXT'
    values_as_values = non_empty
    # 表格日期 / 数字直接按 Python 类型判断
    if all(isinstance(v, (datetime, date)) for v in values_as_values):
        return 'DATETIME' if any(isinstance(v, datetime) for v in values_as_values) else 'DATE'
    if all(isinstance(v, bool) for v in values_as_values):
        return 'BOOLEAN'
    if all(isinstance(v, int) and not isinstance(v, bool) for v in values_as_values):
        return 'INTEGER'
    if all(isinstance(v, (int, float)) and not isinstance(v, bool)
           for v in values_as_values):
        return 'NUMBER'
    texts = [_cell_text(v) for v in values_as_values]
    if all(isinstance(v, str) for v in values_as_values) and all(
            _looks_bool(t) for t in texts):
        return 'BOOLEAN'
    try:
        for text in texts:
            _parse_int(text)
        return 'INTEGER'
    except ValueError:
        pass
    try:
        for text in texts:
            _parse_number(text)
        return 'NUMBER'
    except ValueError:
        pass
    try:
        for text in texts:
            _parse_date(text)
        return 'DATE'
    except ValueError:
        pass
    return 'TEXT'


def import_records(type_obj: DataModelType, *, file_name: str, content: bytes,
                   create_fields: bool = True, user=None) -> dict:
    rows = _read_rows(file_name, content)
    if not rows:
        raise svc.DataSchemaError('文件为空')
    headers = [_cell_text(cell) for cell in rows[0]]
    while headers and not headers[-1]:
        headers.pop()
    if not headers:
        raise svc.DataSchemaError('缺少表头')
    if any(not h for h in headers):
        raise svc.DataSchemaError('表头中有空列，请补齐列名后再导入')
    duplicates = sorted({h for h in headers if headers.count(h) > 1})
    if duplicates:
        raise svc.DataSchemaError(f'表头重复：{"、".join(duplicates)}')
    body = [row for row in rows[1:] if any(_cell_text(c) for c in row)]
    if len(body) > MAX_IMPORT_ROWS:
        raise svc.DataSchemaError(f'单次最多导入 {MAX_IMPORT_ROWS} 行，请拆分文件')
    fields = {f.key: f for f in type_obj.fields.all() if f.is_active}
    by_name = {f.name: f for f in fields.values()}

    report = {
        'totalRows': len(body),
        'imported': 0,
        'skipped': 0,
        'fieldsCreated': [],
        'columns': [],
        'unknownColumns': [],
        'errors': [],
    }
    mapping = []  # (column index, header, field_or_none, system_key_or_none)
    active_by_name = dict(by_name)
    for idx, header in enumerate(headers):
        field_obj = fields.get(header) or active_by_name.get(header)
        system_key = None
        if field_obj is None:
            if header in CODE_HEADERS:
                system_key = 'code'
            elif header in NAME_HEADERS:
                system_key = 'name'
            elif create_fields:
                values = [row[idx] if idx < len(row) else None for row in body]
                if not any(_cell_text(v) for v in values):
                    report['unknownColumns'].append(header)
                    continue
                inferred = _infer_type(values)
                try:
                    field_obj = svc.create_field(type_obj, {
                        'name': header, 'fieldType': inferred,
                    })
                except svc.DataSchemaError as exc:
                    raise svc.DataSchemaError(f'字段「{header}」创建失败：{exc}') from None
                report['fieldsCreated'].append(svc.serialize_field(field_obj))
                fields[field_obj.key] = field_obj
                active_by_name[field_obj.name] = field_obj
            else:
                report['unknownColumns'].append(header)
                continue
        mapping.append((idx, header, field_obj, system_key))
        if field_obj is not None:
            report['columns'].append({
                'header': header, 'key': field_obj.key, 'name': field_obj.name,
                'fieldType': field_obj.field_type,
            })
    if not mapping:
        raise svc.DataSchemaError('没有可导入的列（请检查表头或开启自动创建字段）')

    for row_number, row in enumerate(body, start=2):
        payload = {'data': {}}
        for idx, _header, field_obj, system_key in mapping:
            raw = row[idx] if idx < len(row) else None
            if raw is None or (isinstance(raw, str) and raw.strip() == ''):
                continue
            if system_key == 'name':
                payload['name'] = _cell_text(raw)
            elif system_key == 'code':
                payload['code'] = _cell_text(raw)
            else:
                payload['data'][field_obj.key] = raw
        try:
            svc.create_record(type_obj, payload, user=user)
            report['imported'] += 1
        except svc.DataSchemaError as exc:
            report['skipped'] += 1
            report['errors'].append({'row': row_number, 'message': str(exc)})
            if len(report['errors']) >= 100:
                report['errors'].append({'row': 0, 'message': '错误过多，已停止展示'})
                break
    return report
