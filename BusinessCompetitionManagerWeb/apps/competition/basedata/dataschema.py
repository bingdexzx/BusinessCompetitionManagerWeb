"""数据管理的动态建模层：类型、字段、记录、关系。

这一层只服务数据管理（目录数据），不涉及公司经营、合同和财年。

- 字段定义负责约束与展示（字段键、名称、类型、单位、枚举等）；
- 每个类型一张真实物理表、每个字段一列（字段变更会改表结构）；
- dm_records 只保存全局记录身份，不再存字段值 JSON；
- 关系单独成图，支持关系自身的属性（如配比、数量）；
- 每次发布保存一份结构快照（DataModelSchemaVersion）。
"""

from __future__ import annotations

import copy
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from apps.common.context import get_competition_alias

from . import dataschema_storage as storage
from .models import (
    DataModelField, DataModelObject, DataModelRecord, DataModelRelation,
    DataModelRelationType, DataModelSchemaVersion, DataModelType,
)


class DataSchemaError(Exception):
    """数据结构或数据的业务校验错误（视图映射为 400/409）。"""


class DataSchemaConflict(DataSchemaError):
    """唯一键、基数等冲突。"""


RESERVED_FIELD_KEYS = {
    'id', 'code', 'name', 'typeId', 'typeKey', 'createdAt', 'updatedAt',
    'relations', 'object',
}
FIELD_KEY_RE = re.compile(r'^[\w\u4e00-\u9fff][\w\u4e00-\u9fff]*$')
TYPE_KEY_RE = re.compile(r'^[a-z][a-z0-9_]*$')
RELATION_KEY_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_.-]*$')
MAX_FIELD_KEY = 64
MAX_TYPE_KEY = 64
MAX_RELATION_KEY = 100


def _alias() -> str:
    return get_competition_alias() or 'default'


def _atomic():
    return transaction.atomic(using=_alias())


def _labels(choices) -> dict:
    return {value: label for value, label in choices}


FIELD_TYPE_LABELS = _labels(DataModelField.FieldType.choices)
CARDINALITY_LABELS = _labels(DataModelRelationType.Cardinality.choices)


# ------------------------------------------------------------------ 键名


def validate_type_key(key: str) -> str:
    key = str(key or '').strip()
    if not key:
        raise DataSchemaError('类型键不能为空')
    if len(key) > MAX_TYPE_KEY:
        raise DataSchemaError(f'类型键最长 {MAX_TYPE_KEY} 个字符')
    if not TYPE_KEY_RE.match(key):
        raise DataSchemaError('类型键只能使用小写字母、数字和下划线，且以字母开头')
    return key


def validate_field_key(key: str) -> str:
    key = str(key or '').strip()
    if not key:
        raise DataSchemaError('字段键不能为空')
    if len(key) > MAX_FIELD_KEY:
        raise DataSchemaError(f'字段键最长 {MAX_FIELD_KEY} 个字符')
    if not FIELD_KEY_RE.match(key):
        raise DataSchemaError('字段键只能使用中文、字母、数字和下划线，且不能以数字开头')
    if key in RESERVED_FIELD_KEYS:
        raise DataSchemaError(f'字段键「{key}」是系统保留字段')
    return key


def validate_relation_key(key: str) -> str:
    key = str(key or '').strip()
    if not key:
        raise DataSchemaError('关系键不能为空')
    if len(key) > MAX_RELATION_KEY:
        raise DataSchemaError(f'关系键最长 {MAX_RELATION_KEY} 个字符')
    if not RELATION_KEY_RE.match(key):
        raise DataSchemaError('关系键只能使用字母、数字、下划线、点和短横线，且以字母开头')
    return key


def _safe_field_key(name: str) -> str:
    text = str(name or '').strip()
    text = re.sub(r'\s+', '_', text)
    text = re.sub(r'[^\w\u4e00-\u9fff]+', '_', text, flags=re.UNICODE)
    text = re.sub(r'_+', '_', text).strip('_')
    if not text:
        text = 'field'
    if not re.match(r'^[\w\u4e00-\u9fff]', text):
        text = f'f_{text}'
    text = text[:MAX_FIELD_KEY]
    if text in RESERVED_FIELD_KEYS:
        text = f'{text}_字段'
    return text


def _safe_type_key(name: str) -> str:
    slug = slugify(str(name or '').strip(), allow_unicode=False)
    slug = re.sub(r'[^a-z0-9_]+', '_', slug).strip('_')
    if not slug:
        slug = 'type'
    if slug[0].isdigit():
        slug = f't_{slug}'
    return slug[:MAX_TYPE_KEY]


def generate_type_key(name: str) -> str:
    base = _safe_type_key(name)
    candidate, n = base, 1
    while DataModelType.objects.filter(key=candidate).exists():
        n += 1
        suffix = f'_{n}'
        candidate = f'{base[:MAX_TYPE_KEY - len(suffix)]}{suffix}'
    return candidate


def generate_field_key(type_obj: DataModelType, name: str) -> str:
    base = _safe_field_key(name)
    candidate, n = base, 1
    while type_obj.fields.filter(key=candidate).exists():
        n += 1
        suffix = f'_{n}'
        candidate = f'{base[:MAX_FIELD_KEY - len(suffix)]}{suffix}'
    return candidate


# ------------------------------------------------------------------ 值校验


def _json_safe(value, label: str):
    try:
        json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        raise DataSchemaError(f'{label}不是可保存的 JSON 数据') from None
    return value


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def coerce_value(field_type: str, value, options=None, label: str = '该字段'):
    """把 API/导入值规范成字段定义要求的类型。None 原样返回。"""
    if value is None:
        return None
    field_type = str(field_type or '').upper()
    if field_type == 'TEXT':
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            return str(value)
        raise DataSchemaError(f'{label}需为文本')
    if field_type in ('NUMBER', 'INTEGER'):
        if isinstance(value, bool):
            raise DataSchemaError(f'{label}需为数字')
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, (int, float)):
            number = Decimal(str(value))
        elif isinstance(value, str) and value.strip():
            try:
                number = Decimal(value.strip())
            except InvalidOperation:
                raise DataSchemaError(f'{label}需为数字') from None
        else:
            raise DataSchemaError(f'{label}需为数字')
        if not number.is_finite():
            raise DataSchemaError(f'{label}需为有限数字')
        if field_type == 'INTEGER':
            if number != number.to_integral_value():
                raise DataSchemaError(f'{label}需为整数')
            return int(number)
        return int(number) if number == number.to_integral_value() else float(number)
    if field_type == 'BOOLEAN':
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            text = value.strip().lower()
            if text in ('true', '1', 'yes', 'y', '是'):
                return True
            if text in ('false', '0', 'no', 'n', '否'):
                return False
        raise DataSchemaError(f'{label}需为布尔值')
    if field_type == 'DATE':
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str):
            try:
                return date.fromisoformat(value.strip()).isoformat()
            except ValueError:
                raise DataSchemaError(f'{label}需为 YYYY-MM-DD 格式日期') from None
        raise DataSchemaError(f'{label}需为日期')
    if field_type == 'DATETIME':
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, str):
            text = value.strip()
            try:
                datetime.fromisoformat(text.replace('Z', '+00:00'))
            except ValueError:
                raise DataSchemaError(f'{label}需为 ISO 日期时间') from None
            return text
        raise DataSchemaError(f'{label}需为日期时间')
    if field_type == 'ENUM':
        opts = [str(o) for o in (options or [])]
        if not opts:
            raise DataSchemaError(f'{label}未配置枚举选项')
        text = str(value)
        if text not in opts:
            raise DataSchemaError(f'{label}必须是以下选项之一：{"、".join(opts)}')
        return text
    if field_type == 'LIST':
        if not isinstance(value, list):
            raise DataSchemaError(f'{label}需为列表')
        return _json_safe(value, label)
    if field_type == 'JSON':
        return _json_safe(value, label)
    raise DataSchemaError(f'未知字段类型：{field_type}')


def _normalize_options(options) -> list[str]:
    if options in (None, ''):
        return []
    if not isinstance(options, list):
        raise DataSchemaError('枚举选项必须是数组')
    result = []
    for item in options:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def _field_label(field_obj) -> str:
    return field_obj.name or field_obj.key


def validate_attrs_schema(attrs_schema) -> list[dict]:
    """关系属性定义：和字段定义一样有键、名称、类型、必填、单位。"""
    if attrs_schema in (None, ''):
        return []
    if not isinstance(attrs_schema, list):
        raise DataSchemaError('关系属性定义必须是数组')
    out, seen = [], set()
    for i, raw in enumerate(attrs_schema):
        if not isinstance(raw, dict):
            raise DataSchemaError(f'关系属性[{i}]应为对象')
        key = str(raw.get('key') or '').strip()
        name = str(raw.get('name') or '').strip()
        field_type = str(raw.get('fieldType') or raw.get('field_type') or 'TEXT').upper()
        if not key:
            key = _safe_field_key(name or f'attr_{i + 1}')
        if not FIELD_KEY_RE.match(key):
            raise DataSchemaError(f'关系属性键「{key}」格式不正确')
        if key in RESERVED_FIELD_KEYS:
            raise DataSchemaError(f'关系属性键「{key}」是系统保留字段')
        if not name:
            name = key
        if field_type not in FIELD_TYPE_LABELS:
            raise DataSchemaError(f'关系属性「{name}」类型未知')
        if key in seen:
            raise DataSchemaError(f'关系属性键「{key}」重复')
        seen.add(key)
        item = {
            'key': key, 'name': name, 'fieldType': field_type,
            'unit': str(raw.get('unit') or '').strip(),
            'required': bool(raw.get('required', False)),
        }
        if field_type == 'ENUM':
            item['options'] = _normalize_options(
                raw.get('options') or raw.get('options_json'))
            if not item['options']:
                raise DataSchemaError(f'关系属性「{name}」是枚举，必须提供选项')
        else:
            item['options'] = []
        out.append(item)
    return out


# ------------------------------------------------------------------ 序列化


def serialize_field(field_obj: DataModelField) -> dict:
    return {
        'id': field_obj.pk,
        'typeId': field_obj.type_id,
        'key': field_obj.key,
        'columnName': field_obj.column_name,
        'name': field_obj.name,
        'fieldType': field_obj.field_type,
        'fieldTypeLabel': FIELD_TYPE_LABELS.get(field_obj.field_type, field_obj.field_type),
        'unit': field_obj.unit,
        'required': field_obj.required,
        'unique': field_obj.is_unique,
        'defaultValue': field_obj.default_value,
        'options': field_obj.options or [],
        'description': field_obj.description,
        'sortOrder': field_obj.sort_order,
        'isActive': field_obj.is_active,
        'createdAt': field_obj.created_at.isoformat(),
        'updatedAt': field_obj.updated_at.isoformat(),
    }


def serialize_type(type_obj: DataModelType, *, with_fields: bool = False) -> dict:
    data = {
        'id': type_obj.pk,
        'key': type_obj.key,
        'tableName': type_obj.table_name,
        'name': type_obj.name,
        'description': type_obj.description,
        'icon': type_obj.icon,
        'source': type_obj.source,
        'schemaVersion': type_obj.schema_version,
        'publishedAt': type_obj.published_at.isoformat() if type_obj.published_at else None,
        'isActive': type_obj.is_active,
        'fieldCount': type_obj.fields.filter(is_active=True).count(),
        'recordCount': type_obj.records.count(),
        'createdAt': type_obj.created_at.isoformat(),
        'updatedAt': type_obj.updated_at.isoformat(),
    }
    if with_fields:
        data['fields'] = [
            serialize_field(f) for f in type_obj.fields.all().order_by('sort_order', 'id')
        ]
    return data


def serialize_relation_type(relation_type: DataModelRelationType, type_names=None) -> dict:
    names = type_names or {}
    return {
        'id': relation_type.pk,
        'key': relation_type.key,
        'name': relation_type.name,
        'fromTypeKey': relation_type.from_type_key,
        'toTypeKey': relation_type.to_type_key,
        'fromTypeName': names.get(relation_type.from_type_key, relation_type.from_type_key),
        'toTypeName': names.get(relation_type.to_type_key, relation_type.to_type_key),
        'cardinality': relation_type.cardinality,
        'cardinalityLabel': CARDINALITY_LABELS.get(
            relation_type.cardinality, relation_type.cardinality),
        'attrsSchema': relation_type.attrs_schema or [],
        'description': relation_type.description,
        'isActive': relation_type.is_active,
        'createdAt': relation_type.created_at.isoformat(),
        'updatedAt': relation_type.updated_at.isoformat(),
    }


def serialize_record(record: DataModelRecord, *, links: list | None = None) -> dict:
    data = {
        'id': record.pk,
        'typeId': record.type_id,
        'typeKey': record.type.key if record.type_id else '',
        'code': record.code,
        'name': record.name,
        'data': record.data or {},
        'schemaVersion': record.schema_version,
        'createdAt': record.created_at.isoformat(),
        'updatedAt': record.updated_at.isoformat(),
    }
    if links is not None:
        data['links'] = links
    return data


def _object_label(obj: DataModelObject) -> str:
    if obj.kind == DataModelObject.Kind.RECORD:
        record = (DataModelRecord.objects.filter(pk=obj.ref_id)
                  .only('id', 'name', 'code', 'type_id').first())
        if record is not None:
            return record.name or record.code or f'记录#{record.pk}'
    return f'{obj.kind}#{obj.ref_id}'


def serialize_relation(relation: DataModelRelation, *, type_names=None) -> dict:
    relation_type = relation.relation_type
    from_record = None
    to_record = None
    if relation.from_object.kind == DataModelObject.Kind.RECORD:
        from_record = DataModelRecord.objects.filter(pk=relation.from_object.ref_id).only(
            'id', 'name', 'code', 'type_id').first()
    if relation.to_object.kind == DataModelObject.Kind.RECORD:
        to_record = DataModelRecord.objects.filter(pk=relation.to_object.ref_id).only(
            'id', 'name', 'code', 'type_id').first()
    names = type_names or {}
    return {
        'id': relation.pk,
        'relationTypeId': relation.relation_type_id,
        'relationKey': relation_type.key,
        'relationName': relation_type.name,
        'fromTypeKey': relation_type.from_type_key,
        'toTypeKey': relation_type.to_type_key,
        'cardinality': relation_type.cardinality,
        'fromRecord': (
            {'id': from_record.pk, 'name': from_record.name, 'code': from_record.code}
            if from_record is not None else None),
        'toRecord': (
            {'id': to_record.pk, 'name': to_record.name, 'code': to_record.code}
            if to_record is not None else None),
        'attrs': relation.attrs or {},
        'relationType': serialize_relation_type(relation_type, names),
        'createdAt': relation.created_at.isoformat(),
    }


def type_name_map() -> dict:
    return dict(DataModelType.objects.values_list('key', 'name'))


# ------------------------------------------------------------------ 类型 / 字段


def create_type(payload: dict) -> DataModelType:
    payload = payload if isinstance(payload, dict) else {}
    name = str(payload.get('name') or '').strip()
    if not name:
        raise DataSchemaError('类型名称必填')
    key_raw = str(payload.get('key') or '').strip()
    key = validate_type_key(key_raw) if key_raw else generate_type_key(name)
    if DataModelType.objects.filter(key=key).exists():
        raise DataSchemaConflict(f'类型键「{key}」已存在')
    try:
        with _atomic():
            type_obj = DataModelType.objects.create(
                key=key,
                name=name[:100],
                description=str(payload.get('description') or '').strip(),
                icon=str(payload.get('icon') or '').strip()[:32],
                source=DataModelType.Source.CUSTOM,
            )
            storage.ensure_type_storage(type_obj)
            return type_obj
    except DatabaseError as exc:
        raise DataSchemaError(f'创建类型物理表失败：{exc}') from exc


def update_type(type_obj: DataModelType, payload: dict) -> DataModelType:
    payload = payload if isinstance(payload, dict) else {}
    if 'key' in payload and str(payload['key']).strip() != type_obj.key:
        raise DataSchemaError('类型键创建后不能修改')
    if 'name' in payload:
        name = str(payload.get('name') or '').strip()
        if not name:
            raise DataSchemaError('类型名称不能为空')
        type_obj.name = name[:100]
    if 'description' in payload:
        type_obj.description = str(payload.get('description') or '').strip()
    if 'icon' in payload:
        type_obj.icon = str(payload.get('icon') or '').strip()[:32]
    if 'isActive' in payload:
        type_obj.is_active = bool(payload['isActive'])
    type_obj.save()
    return type_obj


def delete_type(type_obj: DataModelType) -> None:
    if type_obj.records.exists():
        raise DataSchemaConflict('该类型下还有数据记录，不能删除')
    if DataModelRelationType.objects.filter(
            Q(from_type_key=type_obj.key) | Q(to_type_key=type_obj.key)).exists():
        raise DataSchemaConflict('该类型仍被关系定义引用，不能删除')
    try:
        with _atomic():
            storage.drop_type_storage(type_obj)
            type_obj.delete()
    except DatabaseError as exc:
        raise DataSchemaError(f'删除类型物理表失败：{exc}') from exc


def _validate_field_payload(payload: dict, *, creating: bool) -> dict:
    out = {}
    if creating or 'name' in payload:
        name = str(payload.get('name') or '').strip()
        if not name:
            raise DataSchemaError('字段名称必填')
        out['name'] = name[:100]
    if creating or 'fieldType' in payload or 'field_type' in payload:
        raw_type = payload.get('fieldType') or payload.get('field_type') or 'TEXT'
        field_type = str(raw_type).upper()
        if field_type not in FIELD_TYPE_LABELS:
            raise DataSchemaError('字段类型不正确')
        out['field_type'] = field_type
    if 'unit' in payload:
        out['unit'] = str(payload.get('unit') or '').strip()[:32]
    if 'required' in payload:
        out['required'] = bool(payload['required'])
    if 'unique' in payload:
        out['is_unique'] = bool(payload['unique'])
    if 'description' in payload:
        out['description'] = str(payload.get('description') or '').strip()
    if 'sortOrder' in payload:
        try:
            out['sort_order'] = max(int(payload['sortOrder'] or 0), 0)
        except (TypeError, ValueError):
            raise DataSchemaError('排序必须是整数') from None
    if 'isActive' in payload:
        out['is_active'] = bool(payload['isActive'])
    if 'options' in payload:
        out['options'] = _normalize_options(payload['options'])
    if 'defaultValue' in payload or 'default_value' in payload:
        out['default_value'] = payload.get('defaultValue', payload.get('default_value'))
    if 'key' in payload and not creating:
        raw_key = str(payload.get('key') or '').strip()
        if raw_key:
            # 字段键创建后不可改，调用方需要先确认后再更新
            out['_requested_key'] = raw_key
    return out


def create_field(type_obj: DataModelType, payload: dict) -> DataModelField:
    payload = payload if isinstance(payload, dict) else {}
    values = _validate_field_payload(payload, creating=True)
    key_raw = str(payload.get('key') or '').strip()
    key = validate_field_key(key_raw) if key_raw else generate_field_key(
        type_obj, values.get('name') or 'field')
    if type_obj.fields.filter(key=key).exists():
        raise DataSchemaConflict(f'字段键「{key}」已存在')
    field_obj = DataModelField(
        type=type_obj,
        key=key,
        name=values['name'],
        field_type=values.get('field_type', DataModelField.FieldType.TEXT),
        unit=values.get('unit', ''),
        required=values.get('required', False),
        is_unique=values.get('is_unique', False),
        options=values.get('options', []),
        description=values.get('description', ''),
        sort_order=values.get('sort_order', 0),
        is_active=values.get('is_active', True),
        default_value=values.get('default_value'),
    )
    if field_obj.field_type == 'ENUM' and not field_obj.options:
        raise DataSchemaError('枚举字段必须提供选项')
    if field_obj.field_type != 'ENUM':
        field_obj.options = []
    if field_obj.default_value is not None:
        field_obj.default_value = coerce_value(
            field_obj.field_type, field_obj.default_value, field_obj.options,
            label=f'字段「{field_obj.name}」默认值')
    try:
        with _atomic():
            field_obj.save()
            storage.ensure_field_column(field_obj)
    except DatabaseError as exc:
        raise DataSchemaError(f'创建字段物理列失败：{exc}') from exc
    return field_obj


def update_field(field_obj: DataModelField, payload: dict) -> DataModelField:
    payload = payload if isinstance(payload, dict) else {}
    values = _validate_field_payload(payload, creating=False)
    requested_key = values.pop('_requested_key', None)
    if requested_key and requested_key != field_obj.key:
        raise DataSchemaError('字段键创建后不能修改')
    field_type_changed = (
        'field_type' in values and values['field_type'] != field_obj.field_type)
    if field_type_changed:
        if storage.field_has_values(field_obj):
            raise DataSchemaError('字段已有数据，不能修改字段类型')
    old_field_type = field_obj.field_type
    for attr, value in values.items():
        setattr(field_obj, attr, value)
    if field_obj.field_type == 'ENUM' and not field_obj.options:
        raise DataSchemaError('枚举字段必须提供选项')
    if field_obj.field_type != 'ENUM':
        field_obj.options = []
    if field_obj.default_value is not None:
        field_obj.default_value = coerce_value(
            field_obj.field_type, field_obj.default_value, field_obj.options,
            label=f'字段「{field_obj.name}」默认值')
    try:
        with _atomic():
            field_obj.save()
            if field_type_changed:
                storage.ensure_field_column(field_obj)
                storage.alter_field_column_type(field_obj, old_field_type)
    except DatabaseError as exc:
        raise DataSchemaError(f'更新字段物理列失败：{exc}') from exc
    return field_obj


def delete_field(field_obj: DataModelField) -> None:
    if storage.field_has_values(field_obj):
        raise DataSchemaConflict('该字段下已有数据，不能删除；可以改为停用')
    try:
        with _atomic():
            storage.drop_field_column(field_obj)
            field_obj.delete()
    except DatabaseError as exc:
        raise DataSchemaError(f'删除字段物理列失败：{exc}') from exc


def publish_type(type_obj: DataModelType, user=None) -> DataModelSchemaVersion:
    fields = list(type_obj.fields.filter(is_active=True).order_by('sort_order', 'id'))
    for field_obj in fields:
        validate_field_key(field_obj.key)
        if field_obj.field_type == 'ENUM' and not field_obj.options:
            raise DataSchemaError(f'字段「{field_obj.name}」没有枚举选项')
        if field_obj.default_value is not None:
            coerce_value(
                field_obj.field_type, field_obj.default_value, field_obj.options,
                label=f'字段「{field_obj.name}」默认值')
    relations = list(
        DataModelRelationType.objects.filter(
            Q(from_type_key=type_obj.key) | Q(to_type_key=type_obj.key)
        ).order_by('id')
    )
    for relation_type in relations:
        validate_attrs_schema(relation_type.attrs_schema)
    previous = type_obj.versions.order_by('-version').first()
    version = (previous.version if previous else 0) + 1
    snapshot = {
        'key': type_obj.key,
        'name': type_obj.name,
        'fields': [serialize_field(f) for f in fields],
        'relations': [serialize_relation_type(r) for r in relations],
    }
    with _atomic():
        type_obj.schema_version = max(type_obj.schema_version, version)
        type_obj.published_at = timezone.now()
        type_obj.published_by = getattr(user, 'id', None)
        type_obj.save(update_fields=[
            'schema_version', 'published_at', 'published_by', 'updated_at'])
        return DataModelSchemaVersion.objects.create(
            type=type_obj, version=version, schema=snapshot,
            published_by=getattr(user, 'id', None),
            published_by_username=getattr(user, 'username', ''),
        )


# ------------------------------------------------------------------ 记录


def _active_fields(type_obj: DataModelType) -> dict:
    return {f.key: f for f in type_obj.fields.all() if f.is_active}


def validate_record_payload(type_obj: DataModelType, payload: dict, *,
                            existing: DataModelRecord | None = None) -> dict:
    payload = payload if isinstance(payload, dict) else {}
    incoming = payload.get('data', {})
    if incoming is None:
        incoming = {}
    if not isinstance(incoming, dict):
        raise DataSchemaError('data 必须是对象')
    fields = _active_fields(type_obj)
    unknown = [key for key in incoming if key not in fields]
    if unknown:
        raise DataSchemaError(f'存在未定义的字段：{"、".join(sorted(unknown))}')

    if existing is None:
        merged = {}
        for key, field_obj in fields.items():
            if key not in incoming and field_obj.default_value is not None:
                merged[key] = copy.deepcopy(field_obj.default_value)
        merged.update(copy.deepcopy(incoming))
    else:
        merged = copy.deepcopy(existing.data or {})
        merged.update(copy.deepcopy(incoming))

    errors = []
    for key, field_obj in fields.items():
        if key not in merged:
            if field_obj.required:
                errors.append(f'字段「{field_obj.name}」必填')
            continue
        value = merged[key]
        if _is_empty(value) and field_obj.required:
            errors.append(f'字段「{field_obj.name}」必填')
            continue
        try:
            merged[key] = coerce_value(
                field_obj.field_type, value, field_obj.options,
                label=f'字段「{field_obj.name}」')
        except DataSchemaError as exc:
            errors.append(str(exc))
            continue
        if field_obj.is_unique and not _is_empty(merged[key]) and not isinstance(
                merged[key], (list, dict)):
            if storage.unique_value_exists(
                    field_obj, merged[key],
                    exclude_id=existing.pk if existing is not None else None):
                errors.append(f'字段「{field_obj.name}」的值已存在')
    if errors:
        raise DataSchemaError('；'.join(errors))
    return merged


def _record_code_prefix(type_obj: DataModelType) -> str:
    return f'{type_obj.key.upper()}-'


def _next_record_code(type_obj: DataModelType) -> str:
    """按类型生成 ``类型键-0001`` 形式的编码。"""
    prefix = _record_code_prefix(type_obj)
    max_seq = 0
    codes = DataModelRecord.objects.filter(
        type=type_obj, code__startswith=prefix,
    ).values_list('code', flat=True)
    for code in codes:
        suffix = code[len(prefix):]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    seq = max_seq + 1
    while DataModelRecord.objects.filter(
            type=type_obj, code=f'{prefix}{seq:04d}').exists():
        seq += 1
    return f'{prefix}{seq:04d}'


def create_record(type_obj: DataModelType, payload: dict, *, user=None) -> DataModelRecord:
    payload = payload if isinstance(payload, dict) else {}
    code = str(payload.get('code') or '').strip()
    name = str(payload.get('name') or '').strip()
    if code and DataModelRecord.objects.filter(type=type_obj, code=code).exists():
        raise DataSchemaConflict(f'编码「{code}」在该类型下已存在')
    data = validate_record_payload(type_obj, payload, existing=None)
    try:
        with _atomic():
            # 串行分配类型内编码，避免并发创建拿到同一个自动编码。
            DataModelType.objects.select_for_update().filter(pk=type_obj.pk).first()
            if code:
                if DataModelRecord.objects.filter(type=type_obj, code=code).exists():
                    raise DataSchemaConflict(f'编码「{code}」在该类型下已存在')
            else:
                code = _next_record_code(type_obj)
            record = DataModelRecord.objects.create(
                type=type_obj, code=code, name=name[:200],
                schema_version=type_obj.schema_version,
                created_by=getattr(user, 'id', None),
            )
            storage.insert_record_row(record, data)
            _ensure_record_object(record)
            record._dm_data_cache = data
            return record
    except IntegrityError:
        raise DataSchemaConflict('记录与已有数据冲突（编码重复或唯一字段重复）') from None
    except DatabaseError as exc:
        raise DataSchemaError(f'写入物理表失败：{exc}') from exc


def update_record(record: DataModelRecord, payload: dict) -> DataModelRecord:
    payload = payload if isinstance(payload, dict) else {}
    code = record.code
    if 'code' in payload:
        code = str(payload.get('code') or '').strip()
        if code and DataModelRecord.objects.filter(
                type=record.type, code=code).exclude(pk=record.pk).exists():
            raise DataSchemaConflict(f'编码「{code}」在该类型下已存在')
    name = record.name
    if 'name' in payload:
        name = str(payload.get('name') or '').strip()
    if 'data' in payload:
        data = validate_record_payload(record.type, payload, existing=record)
    else:
        data = record.data or {}
    try:
        with _atomic():
            record.code = code
            record.name = name[:200]
            record.schema_version = record.type.schema_version
            record.save(update_fields=[
                'code', 'name', 'schema_version', 'updated_at'])
            storage.update_record_row(record, data)
            record._dm_data_cache = data
            return record
    except IntegrityError:
        raise DataSchemaConflict('记录与已有数据冲突（编码重复或唯一字段重复）') from None
    except DatabaseError as exc:
        raise DataSchemaError(f'写入物理表失败：{exc}') from exc


def delete_record(record: DataModelRecord) -> None:
    obj = DataModelObject.objects.filter(
        kind=DataModelObject.Kind.RECORD, ref_id=record.pk).first()
    with _atomic():
        if obj is not None:
            obj.delete()
        storage.delete_record_row(record)
        record.delete()


# ------------------------------------------------------------------ 关系


def _ensure_record_object(record: DataModelRecord) -> DataModelObject:
    obj, _created = DataModelObject.objects.get_or_create(
        kind=DataModelObject.Kind.RECORD, ref_id=record.pk)
    return obj


def _relation_type_for_write(payload: dict, *, creating: bool,
                             existing: DataModelRelationType | None = None) -> dict:
    payload = payload if isinstance(payload, dict) else {}
    out = {}
    if creating or 'name' in payload:
        name = str(payload.get('name') or '').strip()
        if not name:
            raise DataSchemaError('关系名称必填')
        out['name'] = name[:120]
    if creating or 'fromTypeKey' in payload or 'toTypeKey' in payload:
        from_key = str(payload.get('fromTypeKey') or '').strip()
        to_key = str(payload.get('toTypeKey') or '').strip()
        if not from_key or not to_key:
            raise DataSchemaError('关系来源类型和目标类型必填')
        existing_keys = set(DataModelType.objects.values_list('key', flat=True))
        if from_key not in existing_keys or to_key not in existing_keys:
            raise DataSchemaError('关系来源类型或目标类型不存在')
        out['from_type_key'] = from_key
        out['to_type_key'] = to_key
    if creating or 'cardinality' in payload:
        cardinality = str(payload.get('cardinality') or
                          DataModelRelationType.Cardinality.MANY_TO_MANY)
        if cardinality not in CARDINALITY_LABELS:
            raise DataSchemaError('关系基数不正确')
        out['cardinality'] = cardinality
    if 'attrsSchema' in payload or 'attrs_schema' in payload:
        out['attrs_schema'] = validate_attrs_schema(
            payload.get('attrsSchema', payload.get('attrs_schema')))
    if 'description' in payload:
        out['description'] = str(payload.get('description') or '').strip()
    if 'isActive' in payload:
        out['is_active'] = bool(payload['isActive'])
    if 'key' in payload and not creating:
        requested = str(payload.get('key') or '').strip()
        if requested and requested != existing.key:
            raise DataSchemaError('关系键创建后不能修改')
    return out


def generate_relation_key(payload: dict) -> str:
    from_key = str(payload.get('fromTypeKey') or 'from').strip()
    to_key = str(payload.get('toTypeKey') or 'to').strip()
    base = f'{from_key}.{to_key}'
    candidate, n = base, 1
    while DataModelRelationType.objects.filter(key=candidate).exists():
        n += 1
        candidate = f'{base}.{n}'
    return candidate[:MAX_RELATION_KEY]


def create_relation_type(payload: dict) -> DataModelRelationType:
    payload = payload if isinstance(payload, dict) else {}
    values = _relation_type_for_write(payload, creating=True)
    key_raw = str(payload.get('key') or '').strip()
    key = validate_relation_key(key_raw) if key_raw else generate_relation_key(values)
    if DataModelRelationType.objects.filter(key=key).exists():
        raise DataSchemaConflict(f'关系键「{key}」已存在')
    rt = DataModelRelationType(key=key, **values)
    rt.save()
    return rt


def update_relation_type(relation_type: DataModelRelationType,
                         payload: dict) -> DataModelRelationType:
    payload = payload if isinstance(payload, dict) else {}
    values = _relation_type_for_write(payload, creating=False, existing=relation_type)
    if relation_type.relations.exists():
        if ('from_type_key' in values and values['from_type_key'] != relation_type.from_type_key) \
                or ('to_type_key' in values and values['to_type_key'] != relation_type.to_type_key):
            raise DataSchemaError('关系已有数据，不能修改来源或目标类型')
        if 'cardinality' in values and values['cardinality'] != relation_type.cardinality:
            raise DataSchemaError('关系已有数据，不能修改关系基数')
    for attr, value in values.items():
        setattr(relation_type, attr, value)
    relation_type.save()
    return relation_type


def delete_relation_type(relation_type: DataModelRelationType) -> None:
    if relation_type.relations.exists():
        raise DataSchemaConflict('该关系下还有关联数据，不能删除')
    relation_type.delete()


def _coerce_attrs(relation_type: DataModelRelationType, attrs) -> dict:
    attrs = attrs if isinstance(attrs, dict) else {}
    schema = validate_attrs_schema(relation_type.attrs_schema)
    known = {item['key']: item for item in schema}
    unknown = [key for key in attrs if key not in known]
    if unknown:
        raise DataSchemaError(f'关系属性未定义：{"、".join(sorted(unknown))}')
    result = {}
    for key, spec in known.items():
        if key in attrs:
            value = attrs[key]
        elif spec.get('required'):
            raise DataSchemaError(f'关系属性「{spec["name"]}」必填')
        else:
            continue
        if spec.get('required') and _is_empty(value):
            raise DataSchemaError(f'关系属性「{spec["name"]}」必填')
        result[key] = coerce_value(
            spec['fieldType'], value, spec.get('options'),
            label=f'关系属性「{spec["name"]}」')
    return result


def _record_object(record: DataModelRecord) -> DataModelObject:
    return _ensure_record_object(record)


def create_relation_link(relation_type: DataModelRelationType,
                         from_record: DataModelRecord,
                         to_record: DataModelRecord,
                         attrs: dict | None = None) -> DataModelRelation:
    if not relation_type.is_active:
        raise DataSchemaError('关系定义已停用')
    if from_record.pk == to_record.pk:
        raise DataSchemaError('不能把记录关联到自身')
    from_type = from_record.type
    to_type = to_record.type
    if from_type.key != relation_type.from_type_key or to_type.key != relation_type.to_type_key:
        raise DataSchemaError(
            f'关系「{relation_type.name}」要求 {relation_type.from_type_key} → '
            f'{relation_type.to_type_key}')
    attrs = _coerce_attrs(relation_type, attrs or {})
    from_obj = _record_object(from_record)
    to_obj = _record_object(to_record)
    try:
        with _atomic():
            existing = DataModelRelation.objects.filter(
                relation_type=relation_type)
            if existing.filter(
                    from_object=from_obj, to_object=to_obj).exists():
                raise DataSchemaConflict('这两个对象之间已经存在该关系')
            if relation_type.cardinality == DataModelRelationType.Cardinality.ONE_TO_ONE:
                if existing.filter(Q(from_object=from_obj) | Q(to_object=to_obj)).exists():
                    raise DataSchemaConflict('该关系是一对一，来源或目标已经有关联')
            elif relation_type.cardinality == DataModelRelationType.Cardinality.ONE_TO_MANY:
                # 一个来源对应多个目标：每个目标只能归属一个来源
                if existing.filter(to_object=to_obj).exists():
                    raise DataSchemaConflict('该关系是一对多，目标对象已经属于其他来源')
            elif relation_type.cardinality == DataModelRelationType.Cardinality.MANY_TO_ONE:
                # 多个来源对应一个目标：每个来源只能有一个目标
                if existing.filter(from_object=from_obj).exists():
                    raise DataSchemaConflict('该关系是多对一，来源对象已经关联了其他目标')
            link = DataModelRelation.objects.create(
                relation_type=relation_type, from_object=from_obj,
                to_object=to_obj, attrs=attrs,
            )
            return link
    except IntegrityError:
        raise DataSchemaConflict('关系已存在') from None


def delete_relation_link(link: DataModelRelation) -> None:
    link.delete()


def links_for_record(record: DataModelRecord) -> list:
    obj = _ensure_record_object(record)
    links = list(
        DataModelRelation.objects.select_related(
            'relation_type', 'from_object', 'to_object').filter(
            Q(from_object=obj) | Q(to_object=obj)).order_by('id')
    )
    names = type_name_map()
    return [serialize_relation(link, type_names=names) for link in links]


def outgoing_links_for_records(records) -> dict[int, list[dict]]:
    """批量取记录的外向关系（列表页展示配比/前置依赖用）。"""
    records = list(records)
    result = {record.pk: [] for record in records}
    if not records:
        return result
    objects = list(
        DataModelObject.objects.filter(
            kind=DataModelObject.Kind.RECORD,
            ref_id__in=list(result),
        )
    )
    record_for_object = {obj.pk: obj.ref_id for obj in objects}
    if not record_for_object:
        return result
    links = list(
        DataModelRelation.objects.filter(
            from_object_id__in=list(record_for_object)
        ).select_related('relation_type', 'to_object').order_by('id')
    )
    target_ids = {
        link.to_object.ref_id for link in links
        if link.to_object.kind == DataModelObject.Kind.RECORD
    }
    targets = {
        record.pk: record
        for record in DataModelRecord.objects.filter(
            pk__in=target_ids).select_related('type')
    } if target_ids else {}
    for link in links:
        record_id = record_for_object.get(link.from_object_id)
        if record_id is None or link.to_object.kind != DataModelObject.Kind.RECORD:
            continue
        target = targets.get(link.to_object.ref_id)
        if target is None:
            continue
        relation_type = link.relation_type
        result[record_id].append({
            'id': link.pk,
            'relationKey': relation_type.key,
            'relationName': relation_type.name,
            'toTypeKey': target.type.key,
            'targetId': target.pk,
            'targetName': target.name,
            'targetCode': target.code,
            'attrs': link.attrs or {},
        })
    return result


def links_for_relation_type(relation_type: DataModelRelationType) -> list:
    names = type_name_map()
    links = DataModelRelation.objects.select_related(
        'relation_type', 'from_object', 'to_object').filter(
        relation_type=relation_type).order_by('id')
    return [serialize_relation(link, type_names=names) for link in links]


def validate_relation_type_payload(payload: dict, *, creating: bool):
    """供视图复用的小校验入口。"""
    return _relation_type_for_write(payload, creating=creating)


# ------------------------------------------------------------------ 插件 / 兼容读取


def raw_record_data(record: DataModelRecord) -> dict:
    """动态记录对插件/兼容接口暴露的完整原始字段：name、code + 自定义字段值。"""
    data = copy.deepcopy(record.data or {})
    data['name'] = record.name
    data['code'] = record.code
    return data


def record_by_name(type_key: str, name: str) -> DataModelRecord | None:
    if not type_key or name is None:
        return None
    return (DataModelRecord.objects.filter(
        type__key=str(type_key).strip(), name=str(name).strip())
        .select_related('type').order_by('id').first())


def records_by_type_key(type_key: str, *, with_data: bool = False):
    qs = DataModelRecord.objects.filter(
        type__key=str(type_key).strip()).select_related('type').order_by('id')
    if with_data:
        records = list(qs)
        storage.attach_record_data(records)
        return records
    return qs


def raw_records_map(type_key: str) -> dict:
    """类型键 → ``{名称: 原始字段}``（供插件 ctx.item/ctx.items）。"""
    return {
        record.name: raw_record_data(record)
        for record in records_by_type_key(type_key, with_data=True)
    }


def item_exists(type_key: str, name: str) -> bool:
    if name is None:
        return False
    return DataModelRecord.objects.filter(
        type__key=str(type_key).strip(), name=str(name).strip()).exists()


def linked_items(type_key: str, name: str, relation_key: str | None = None,
                 direction: str = 'both') -> list:
    """按插件/外部读取口径，返回一条记录的关系（另一端是原始字段）。

    每项：
    ``{relation, direction, attrs, type, name, id, data}``
    direction 是从当前记录的视角：`out` 当前 → 对方，`in` 对方 → 当前。
    """
    record = record_by_name(type_key, name)
    if record is None:
        return []
    obj = DataModelObject.objects.filter(
        kind=DataModelObject.Kind.RECORD, ref_id=record.pk).first()
    if obj is None:
        return []
    direction = str(direction or 'both').lower()
    filters = {}
    if direction == 'out':
        link_qs = DataModelRelation.objects.filter(from_object=obj)
    elif direction == 'in':
        link_qs = DataModelRelation.objects.filter(to_object=obj)
    else:
        link_qs = DataModelRelation.objects.filter(
            Q(from_object=obj) | Q(to_object=obj))
    if relation_key:
        filters['relation_type__key'] = relation_key
    links = list(link_qs.filter(**filters).select_related(
        'relation_type', 'from_object', 'to_object').order_by('id'))
    out = []
    for link in links:
        is_out = link.from_object_id == obj.pk
        other = link.to_object if is_out else link.from_object
        other_record = None
        if other.kind == DataModelObject.Kind.RECORD:
            other_record = DataModelRecord.objects.select_related('type').filter(
                pk=other.ref_id).first()
        if other_record is None:
            continue
        out.append({
            'id': other_record.pk,
            'relation': link.relation_type.key,
            'relation_name': link.relation_type.name,
            'direction': 'out' if is_out else 'in',
            'attrs': link.attrs or {},
            'type': other_record.type.key,
            'name': other_record.name,
            'data': raw_record_data(other_record),
        })
    return out
