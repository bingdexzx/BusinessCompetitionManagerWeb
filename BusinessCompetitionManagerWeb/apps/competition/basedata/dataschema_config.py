"""数据建模配置的导出与导入。

导出只包含类型、字段和关系定义，不包含记录数据、物理表名、列名或发布版本。
导入采用合并方式：按类型键、字段键和关系键匹配，已有项更新、缺失项创建；文件之外
的类型、字段、关系和记录保持不变。导入在一个事务内执行，遇到不兼容变更时整体回滚。
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.common.context import get_competition_alias

from . import dataschema as svc
from . import dataschema_storage as storage
from .models import DataModelRelationType, DataModelType

CONFIG_FORMAT = 'bcm-data-model-config'
CONFIG_VERSION = 1
_TYPE_SOURCES = {choice[0] for choice in DataModelType.Source.choices}


def _field_config(field_obj) -> dict:
    return {
        'key': field_obj.key,
        'name': field_obj.name,
        'fieldType': field_obj.field_type,
        'unit': field_obj.unit,
        'required': field_obj.required,
        'unique': field_obj.is_unique,
        'defaultValue': field_obj.default_value,
        'options': field_obj.options or [],
        'description': field_obj.description,
        'sortOrder': field_obj.sort_order,
        'isActive': field_obj.is_active,
    }


def _type_config(type_obj) -> dict:
    return {
        'key': type_obj.key,
        'name': type_obj.name,
        'description': type_obj.description,
        'icon': type_obj.icon,
        'source': type_obj.source,
        'isActive': type_obj.is_active,
        'fields': [_field_config(f) for f in type_obj.fields.all()],
    }


def _relation_config(relation_type) -> dict:
    return {
        'key': relation_type.key,
        'name': relation_type.name,
        'fromTypeKey': relation_type.from_type_key,
        'toTypeKey': relation_type.to_type_key,
        'cardinality': relation_type.cardinality,
        'attrsSchema': relation_type.attrs_schema or [],
        'description': relation_type.description,
        'isActive': relation_type.is_active,
    }


def export_config() -> dict:
    """导出当前比赛库的全部数据建模配置。"""
    types = DataModelType.objects.prefetch_related('fields').order_by('id')
    relations = DataModelRelationType.objects.order_by('id')
    return {
        'format': CONFIG_FORMAT,
        'version': CONFIG_VERSION,
        'exportedAt': timezone.now().isoformat(),
        'types': [_type_config(t) for t in types],
        'relations': [_relation_config(r) for r in relations],
    }


def _config_dict(payload) -> dict:
    if not isinstance(payload, dict):
        raise svc.DataSchemaError('配置文件格式不正确')
    if payload.get('format') != CONFIG_FORMAT:
        raise svc.DataSchemaError('不是有效的数据建模配置文件')
    if payload.get('version') != CONFIG_VERSION:
        raise svc.DataSchemaError('配置文件版本不受支持，请使用当前版本导出的文件')
    return payload


def _prepare_types(raw_types) -> list[dict]:
    if not isinstance(raw_types, list):
        raise svc.DataSchemaError('配置缺少类型列表')
    prepared = []
    seen_types: set[str] = set()
    for index, raw in enumerate(raw_types, start=1):
        if not isinstance(raw, dict):
            raise svc.DataSchemaError(f'第 {index} 个类型配置格式不正确')
        key = svc.validate_type_key(raw.get('key'))
        name = str(raw.get('name') or '').strip()
        if not name:
            raise svc.DataSchemaError(f'类型「{key}」的名称必填')
        if key in seen_types:
            raise svc.DataSchemaError(f'配置文件中的类型键「{key}」重复')
        seen_types.add(key)

        source = str(raw.get('source') or DataModelType.Source.CUSTOM).upper()
        if source not in _TYPE_SOURCES:
            raise svc.DataSchemaError(f'类型「{name}」的来源标记不正确')

        raw_fields = raw.get('fields', [])
        if raw_fields is None:
            raw_fields = []
        if not isinstance(raw_fields, list):
            raise svc.DataSchemaError(f'类型「{name}」的字段配置必须是数组')
        fields = []
        seen_fields: set[str] = set()
        for field_index, field_raw in enumerate(raw_fields, start=1):
            if not isinstance(field_raw, dict):
                raise svc.DataSchemaError(
                    f'类型「{name}」的第 {field_index} 个字段配置格式不正确')
            field_key = svc.validate_field_key(field_raw.get('key'))
            field_name = str(field_raw.get('name') or '').strip()
            if not field_name:
                raise svc.DataSchemaError(f'类型「{name}」的字段「{field_key}」名称必填')
            if field_key in seen_fields:
                raise svc.DataSchemaError(
                    f'类型「{name}」中的字段键「{field_key}」重复')
            seen_fields.add(field_key)
            field_type = str(field_raw.get('fieldType') or 'TEXT').upper()
            if field_type not in svc.FIELD_TYPE_LABELS:
                raise svc.DataSchemaError(
                    f'类型「{name}」的字段「{field_name}」类型不正确')
            options = field_raw.get('options')
            if options is None:
                options = []
            if not isinstance(options, list):
                raise svc.DataSchemaError(
                    f'类型「{name}」的字段「{field_name}」选项必须是数组')
            fields.append({
                'key': field_key,
                'name': field_name,
                'fieldType': field_type,
                'unit': str(field_raw.get('unit') or '').strip(),
                'required': bool(field_raw.get('required', False)),
                'unique': bool(field_raw.get('unique', False)),
                'defaultValue': field_raw.get('defaultValue'),
                'options': options,
                'description': str(field_raw.get('description') or '').strip(),
                'sortOrder': field_raw.get('sortOrder', 0),
                'isActive': bool(field_raw.get('isActive', True)),
            })

        prepared.append({
            'key': key,
            'name': name,
            'description': str(raw.get('description') or '').strip(),
            'icon': str(raw.get('icon') or '').strip(),
            'source': source,
            'isActive': bool(raw.get('isActive', True)),
            'fields': fields,
        })
    return prepared


def _prepare_relations(raw_relations) -> list[dict]:
    if raw_relations is None:
        raw_relations = []
    if not isinstance(raw_relations, list):
        raise svc.DataSchemaError('配置中的关系列表格式不正确')
    prepared = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_relations, start=1):
        if not isinstance(raw, dict):
            raise svc.DataSchemaError(f'第 {index} 条关系配置格式不正确')
        key = svc.validate_relation_key(raw.get('key'))
        if key in seen:
            raise svc.DataSchemaError(f'配置文件中的关系键「{key}」重复')
        seen.add(key)
        name = str(raw.get('name') or '').strip()
        if not name:
            raise svc.DataSchemaError(f'关系「{key}」的名称必填')
        from_type_key = svc.validate_type_key(raw.get('fromTypeKey'))
        to_type_key = svc.validate_type_key(raw.get('toTypeKey'))
        cardinality = str(
            raw.get('cardinality')
            or DataModelRelationType.Cardinality.MANY_TO_MANY
        )
        if cardinality not in svc.CARDINALITY_LABELS:
            raise svc.DataSchemaError(f'关系「{name}」的基数不正确')
        prepared.append({
            'key': key,
            'name': name,
            'fromTypeKey': from_type_key,
            'toTypeKey': to_type_key,
            'cardinality': cardinality,
            'attrsSchema': svc.validate_attrs_schema(raw.get('attrsSchema')),
            'description': str(raw.get('description') or '').strip(),
            'isActive': bool(raw.get('isActive', True)),
        })
    return prepared


def _prepare(payload) -> dict:
    payload = _config_dict(payload)
    types = _prepare_types(payload.get('types'))
    relations = _prepare_relations(payload.get('relations'))
    existing_keys = set(DataModelType.objects.values_list('key', flat=True))
    all_keys = existing_keys | {t['key'] for t in types}
    for relation in relations:
        if (relation['fromTypeKey'] not in all_keys
                or relation['toTypeKey'] not in all_keys):
            raise svc.DataSchemaError(
                f'关系「{relation["name"]}」引用的数据类型不存在')
    return {'types': types, 'relations': relations}


def _check_conflicts(config: dict) -> None:
    existing_types = {
        t.key: t
        for t in DataModelType.objects.prefetch_related('fields').all()
    }
    for type_data in config['types']:
        type_obj = existing_types.get(type_data['key'])
        if type_obj is None:
            continue
        existing_fields = {f.key: f for f in type_obj.fields.all()}
        for field_data in type_data['fields']:
            field_obj = existing_fields.get(field_data['key'])
            if (field_obj is not None
                    and field_obj.field_type != field_data['fieldType']
                    and storage.field_has_values(field_obj)):
                raise svc.DataSchemaConflict(
                    f'类型「{type_obj.name}」的字段「{field_obj.name}」已有数据，'
                    '不能修改字段类型')

    existing_relations = {
        r.key: r for r in DataModelRelationType.objects.all()
    }
    for relation_data in config['relations']:
        relation_obj = existing_relations.get(relation_data['key'])
        if relation_obj is None or not relation_obj.relations.exists():
            continue
        if (relation_data['fromTypeKey'] != relation_obj.from_type_key
                or relation_data['toTypeKey'] != relation_obj.to_type_key
                or relation_data['cardinality'] != relation_obj.cardinality):
            raise svc.DataSchemaConflict(
                f'关系「{relation_obj.name}」已有数据，'
                '不能修改来源类型、目标类型或基数')


def _apply(config: dict) -> dict:
    report = {
        'ok': True,
        'typesCreated': 0,
        'typesUpdated': 0,
        'fieldsCreated': 0,
        'fieldsUpdated': 0,
        'relationsCreated': 0,
        'relationsUpdated': 0,
    }
    existing_types = {
        t.key: t
        for t in DataModelType.objects.prefetch_related('fields').all()
    }

    for type_data in config['types']:
        type_obj = existing_types.get(type_data['key'])
        if type_obj is None:
            type_obj = svc.create_type({
                'key': type_data['key'],
                'name': type_data['name'],
                'description': type_data['description'],
                'icon': type_data['icon'],
            })
            update_fields = []
            if type_obj.source != type_data['source']:
                type_obj.source = type_data['source']
                update_fields.append('source')
            if type_obj.is_active != type_data['isActive']:
                type_obj.is_active = type_data['isActive']
                update_fields.append('is_active')
            if update_fields:
                update_fields.append('updated_at')
                type_obj.save(update_fields=update_fields)
            report['typesCreated'] += 1
        else:
            type_obj = svc.update_type(type_obj, {
                'name': type_data['name'],
                'description': type_data['description'],
                'icon': type_data['icon'],
                'isActive': type_data['isActive'],
            })
            report['typesUpdated'] += 1

        existing_fields = {f.key: f for f in type_obj.fields.all()}
        for field_data in type_data['fields']:
            field_obj = existing_fields.get(field_data['key'])
            if field_obj is None:
                svc.create_field(type_obj, field_data)
                report['fieldsCreated'] += 1
            else:
                svc.update_field(field_obj, field_data)
                report['fieldsUpdated'] += 1

    existing_relations = {
        r.key: r for r in DataModelRelationType.objects.all()
    }
    for relation_data in config['relations']:
        relation_obj = existing_relations.get(relation_data['key'])
        if relation_obj is None:
            svc.create_relation_type(relation_data)
            report['relationsCreated'] += 1
        else:
            svc.update_relation_type(relation_obj, relation_data)
            report['relationsUpdated'] += 1
    return report


def import_config(payload) -> dict:
    """合并导入数据建模配置，返回各类对象的新增/更新数量。"""
    config = _prepare(payload)
    _check_conflicts(config)
    alias = get_competition_alias() or 'default'
    with transaction.atomic(using=alias):
        return _apply(config)
