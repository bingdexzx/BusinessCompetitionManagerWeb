"""动态类型的分栏物理存储。

每个动态类型一张真实表（旧的默认类型沿用 materials / products 等表名），
每个字段一列；``dm_records`` 只保留全局记录身份，不再保存字段 JSON。
SQL 全部使用当前比赛库 alias 与带引号标识符，避免字段键/类型键进入 SQL。
"""

from __future__ import annotations

import re
import json
from datetime import date, datetime
from decimal import Decimal

from django.db import connections
from django.utils import timezone
from psycopg2.extras import Json

from apps.common.context import get_competition_alias

from .models import DataModelField, DataModelType

SYSTEM_COLUMNS = ('id', 'code', 'name', 'created_at', 'updated_at')
META_TABLES = {
    'dm_types', 'dm_fields', 'dm_records', 'dm_objects',
    'dm_relation_types', 'dm_relations', 'dm_schema_versions',
}
SAFE_IDENT_RE = re.compile(r'^[a-z_][a-z0-9_]*$')
MAX_IDENT = 63

FIELD_SQL_TYPES = {
    'TEXT': 'text',
    'NUMBER': 'numeric',
    'INTEGER': 'bigint',
    'BOOLEAN': 'boolean',
    'DATE': 'date',
    'DATETIME': 'timestamp with time zone',
    'ENUM': 'text',
    'LIST': 'jsonb',
    'JSON': 'jsonb',
}


def _alias() -> str:
    return get_competition_alias() or 'default'


def _conn(alias: str | None = None):
    return connections[alias or _alias()]


def _q(alias: str, name: str) -> str:
    return _conn(alias).ops.quote_name(name)


def _existing_tables(alias: str) -> set[str]:
    return set(_conn(alias).introspection.table_names())


def _table_exists(alias: str, table_name: str) -> bool:
    if not table_name:
        return False
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            'SELECT to_regclass(%s) IS NOT NULL', [table_name])
        return bool(cursor.fetchone()[0])


def _column_names(alias: str, table_name: str) -> set[str]:
    if not table_name:
        return set()
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            'SELECT column_name FROM information_schema.columns '
            'WHERE table_name = %s AND table_schema = current_schema()',
            [table_name],
        )
        return {row[0] for row in cursor.fetchall()}


def sql_type(field_type: str) -> str:
    return FIELD_SQL_TYPES.get(str(field_type or 'TEXT').upper(), 'text')


def _safe_candidate(name: str) -> str:
    name = str(name or '').strip().lower()
    if (name and len(name) <= MAX_IDENT and SAFE_IDENT_RE.fullmatch(name)
            and name not in SYSTEM_COLUMNS):
        return name
    return ''


# ------------------------------------------------------------------ 表/列分配


def allocate_table_name(type_obj: DataModelType) -> str:
    """为类型分配一个物理表名：优先用类型键，冲突/超长时用 dm_type_<id>。"""
    if type_obj.table_name:
        return type_obj.table_name
    alias = _alias()
    taken = _existing_tables(alias) | META_TABLES
    candidate = _safe_candidate(type_obj.key) or f'dm_type_{type_obj.pk}'
    if candidate in taken:
        base = f'dm_type_{type_obj.pk}'
        candidate = base
        suffix = 1
        while candidate in taken:
            candidate = f'{base[:MAX_IDENT - 4]}_{suffix}'
            suffix += 1
    type_obj.table_name = candidate[:MAX_IDENT]
    type_obj.save(update_fields=['table_name', 'updated_at'])
    return type_obj.table_name


def ensure_base_table(type_obj: DataModelType) -> str:
    table = allocate_table_name(type_obj)
    alias = _alias()
    if _table_exists(alias, table):
        return table
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'CREATE TABLE IF NOT EXISTS {_q(alias, table)} ('
            f'{_q(alias, "id")} bigint PRIMARY KEY, '
            f'{_q(alias, "code")} varchar(128) NOT NULL DEFAULT \'\', '
            f'{_q(alias, "name")} varchar(200) NOT NULL DEFAULT \'\', '
            f'{_q(alias, "created_at")} timestamp with time zone NOT NULL, '
            f'{_q(alias, "updated_at")} timestamp with time zone NOT NULL'
            ')'
        )
    return table


def ensure_type_storage(type_obj: DataModelType) -> str:
    """确保类型物理表及当前所有字段列都存在；幂等。"""
    table = ensure_base_table(type_obj)
    alias = _alias()
    existing = _column_names(alias, table)
    for field_obj in (DataModelField.objects.using(alias)
                      .filter(type_id=type_obj.pk).order_by('id')):
        if field_obj.column_name and field_obj.column_name in existing:
            continue
        if not field_obj.column_name:
            allocate_column_name(field_obj)
        ensure_field_column(field_obj)
    return table


def _allocate_column_name(field_obj: DataModelField) -> str:
    alias = _alias()
    existing = set(
        DataModelField.objects.using(alias)
        .filter(type_id=field_obj.type_id).exclude(pk=field_obj.pk)
        .exclude(column_name='').values_list('column_name', flat=True)
    ) | set(SYSTEM_COLUMNS)
    candidate = _safe_candidate(field_obj.key)
    if not candidate or candidate in existing:
        candidate = f'field_{field_obj.pk}'
    base = candidate
    suffix = 1
    while candidate in existing or len(candidate) > MAX_IDENT:
        candidate = f'{base[:MAX_IDENT - 4]}_{suffix}'
        suffix += 1
    field_obj.column_name = candidate
    field_obj.save(update_fields=['column_name', 'updated_at'])
    return candidate


def allocate_column_name(field_obj: DataModelField) -> str:
    if field_obj.column_name:
        return field_obj.column_name
    return _allocate_column_name(field_obj)


def ensure_field_column(field_obj: DataModelField) -> str:
    ensure_base_table(field_obj.type)
    alias = _alias()
    column = allocate_column_name(field_obj)
    existing = _column_names(alias, field_obj.type.table_name)
    if column in existing:
        return column
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'ALTER TABLE {_q(alias, field_obj.type.table_name)} '
            f'ADD COLUMN {_q(alias, column)} {sql_type(field_obj.field_type)}'
        )
    return column


def alter_field_column_type(field_obj: DataModelField, old_type: str) -> None:
    if old_type == field_obj.field_type:
        return
    alias = _alias()
    table = field_obj.type.table_name
    column = field_obj.column_name
    if not table or not column:
        return
    target = sql_type(field_obj.field_type)
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'ALTER TABLE {_q(alias, table)} '
            f'ALTER COLUMN {_q(alias, column)} TYPE {target} '
            f'USING CAST({_q(alias, column)} AS {target})'
        )


def drop_field_column(field_obj: DataModelField) -> None:
    alias = _alias()
    table = field_obj.type.table_name
    column = field_obj.column_name
    if not table or not column:
        return
    if not _table_exists(alias, table):
        return
    if column not in _column_names(alias, table):
        return
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'ALTER TABLE {_q(alias, table)} '
            f'DROP COLUMN {_q(alias, column)}'
        )


def drop_type_storage(type_obj: DataModelType) -> None:
    alias = _alias()
    if type_obj.table_name and type_obj.table_name not in META_TABLES:
        with _conn(alias).cursor() as cursor:
            cursor.execute(
                f'DROP TABLE IF EXISTS {_q(alias, type_obj.table_name)}')


def field_has_values(field_obj: DataModelField) -> bool:
    alias = _alias()
    table = field_obj.type.table_name
    column = field_obj.column_name
    if not table or not column or not _table_exists(alias, table):
        return False
    if column not in _column_names(alias, table):
        return False
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'SELECT 1 FROM {_q(alias, table)} '
            f'WHERE {_q(alias, column)} IS NOT NULL LIMIT 1')
        return cursor.fetchone() is not None


# ------------------------------------------------------------------ 值转换


def _to_db(field_type: str, value):
    if value is None:
        return None
    field_type = str(field_type or 'TEXT').upper()
    if field_type in ('TEXT', 'ENUM'):
        return str(value)
    if field_type == 'NUMBER':
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))
    if field_type == 'INTEGER':
        return int(value)
    if field_type == 'BOOLEAN':
        return bool(value)
    if field_type == 'DATE':
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])
    if field_type == 'DATETIME':
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if isinstance(value, datetime) and timezone.is_naive(value):
            value = timezone.make_aware(value, timezone.get_current_timezone())
        return value
    if field_type in ('LIST', 'JSON'):
        return Json(value)
    return value


def _from_db(field_type: str, value):
    if value is None:
        return None
    field_type = str(field_type or 'TEXT').upper()
    if field_type == 'NUMBER':
        if isinstance(value, Decimal):
            return int(value) if value == value.to_integral_value() else float(value)
        if isinstance(value, float):
            return int(value) if value.is_integer() else value
        return value
    if field_type == 'INTEGER':
        return int(value)
    if field_type == 'BOOLEAN':
        return bool(value)
    if field_type == 'DATE':
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return str(value)
    if field_type == 'DATETIME':
        if isinstance(value, datetime):
            if timezone.is_aware(value):
                value = timezone.localtime(value).replace(tzinfo=None)
            return value.isoformat()
        return str(value)
    if field_type in ('LIST', 'JSON') and isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


# ------------------------------------------------------------------ 记录读写


def _fields_for(type_obj: DataModelType):
    alias = _alias()
    return list(
        DataModelField.objects.using(alias)
        .filter(type_id=type_obj.pk).order_by('id')
    )


def attach_record_data(records) -> list:
    """批量把物理列值读到 ``record._dm_data_cache``，避免逐条 N+1。"""
    records = [record for record in records if record is not None]
    pending = [record for record in records
               if not hasattr(record, '_dm_data_cache')]
    if not pending:
        return records
    alias = _alias()
    grouped: dict[int, list] = {}
    for record in pending:
        grouped.setdefault(record.type_id, []).append(record)
    for type_id, group in grouped.items():
        type_obj = group[0].type if getattr(group[0], 'type', None) else (
            DataModelType.objects.using(alias).filter(pk=type_id).first())
        if type_obj is None or not type_obj.table_name:
            for record in group:
                record._dm_data_cache = {}
            continue
        fields = _fields_for(type_obj)
        table = type_obj.table_name
        ids = [record.pk for record in group]
        columns = [field.column_name for field in fields if field.column_name]
        select_parts = [_q(alias, 'id')] + [
            _q(alias, column) for column in columns]
        placeholders = ','.join(['%s'] * len(ids))
        sql = (
            f'SELECT {", ".join(select_parts)} '
            f'FROM {_q(alias, table)} WHERE {_q(alias, "id")} IN ({placeholders})'
        )
        rows = {}
        with _conn(alias).cursor() as cursor:
            cursor.execute(sql, ids)
            for row in cursor.fetchall():
                rows[row[0]] = row[1:]
        for record in group:
            values = rows.get(record.pk)
            if values is None:
                record._dm_data_cache = {}
                continue
            by_column = dict(zip(columns, values))
            record._dm_data_cache = {
                field.key: _from_db(field.field_type, by_column.get(field.column_name))
                for field in fields
            }
    return records


def load_record_data(record) -> dict:
    attach_record_data([record])
    return getattr(record, '_dm_data_cache', {})


def _row_payload(record, data: dict):
    type_obj = record.type
    fields = _fields_for(type_obj)
    columns = ['id', 'code', 'name']
    params = [record.pk, record.code or '', record.name or '']
    for field in fields:
        columns.append(field.column_name)
        params.append(_to_db(field.field_type, (data or {}).get(field.key)))
    columns.extend(['created_at', 'updated_at'])
    params.extend([record.created_at, record.updated_at])
    return columns, params


def insert_record_row(record, data: dict) -> None:
    alias = _alias()
    columns, params = _row_payload(record, data)
    table = record.type.table_name
    cols = ', '.join(_q(alias, column) for column in columns)
    placeholders = ', '.join(['%s'] * len(params))
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'INSERT INTO {_q(alias, table)} ({cols}) VALUES ({placeholders})',
            params,
        )


def update_record_row(record, data: dict) -> None:
    alias = _alias()
    columns, params = _row_payload(record, data)
    table = record.type.table_name
    set_columns = [column for column in columns if column not in ('id', 'created_at')]
    set_values = [
        params[columns.index(column)] for column in set_columns
    ]
    assignments = ', '.join(
        f'{_q(alias, column)} = %s' for column in set_columns)
    sql = (
        f'UPDATE {_q(alias, table)} SET {assignments} '
        f'WHERE {_q(alias, "id")} = %s'
    )
    with _conn(alias).cursor() as cursor:
        cursor.execute(sql, set_values + [record.pk])
        if cursor.rowcount == 0:
            insert_record_row(record, data)


def delete_record_row(record) -> None:
    alias = _alias()
    table = record.type.table_name
    if not table or not _table_exists(alias, table):
        return
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'DELETE FROM {_q(alias, table)} WHERE {_q(alias, "id")} = %s',
            [record.pk],
        )


def filter_record_ids(type_obj: DataModelType, conditions: dict) -> list[int]:
    """按物理列等值查询，返回匹配记录 ID。conditions: 字段键 → 已校验的值。"""
    if not conditions:
        return []
    alias = _alias()
    fields = {field.key: field for field in _fields_for(type_obj)}
    clauses, params = [], []
    for key, value in conditions.items():
        field = fields.get(key)
        if field is None or not field.column_name:
            continue
        clauses.append(f'{_q(alias, field.column_name)} = %s')
        params.append(_to_db(field.field_type, value))
    if not clauses:
        return []
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            f'SELECT {_q(alias, "id")} FROM {_q(alias, type_obj.table_name)} '
            f'WHERE {" AND ".join(clauses)}',
            params,
        )
        return [row[0] for row in cursor.fetchall()]


def unique_value_exists(field_obj: DataModelField, value, exclude_id=None) -> bool:
    alias = _alias()
    table = field_obj.type.table_name
    column = field_obj.column_name
    if not table or not column:
        return False
    with _conn(alias).cursor() as cursor:
        sql = (
            f'SELECT 1 FROM {_q(alias, table)} '
            f'WHERE {_q(alias, column)} = %s'
        )
        params = [_to_db(field_obj.field_type, value)]
        if exclude_id is not None:
            sql += f' AND {_q(alias, "id")} <> %s'
            params.append(exclude_id)
        sql += ' LIMIT 1'
        cursor.execute(sql, params)
        return cursor.fetchone() is not None


def table_columns_info(type_obj: DataModelType) -> list[dict]:
    """供测试/诊断：物理表的列名与 SQL 类型。"""
    alias = _alias()
    table = type_obj.table_name
    if not table:
        return []
    with _conn(alias).cursor() as cursor:
        cursor.execute(
            'SELECT column_name, data_type FROM information_schema.columns '
            'WHERE table_name = %s AND table_schema = current_schema() '
            'ORDER BY ordinal_position',
            [table],
        )
        return [{'name': row[0], 'dataType': row[1]} for row in cursor.fetchall()]
