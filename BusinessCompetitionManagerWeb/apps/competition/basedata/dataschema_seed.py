"""系统默认数据模型（类型/字段/关系）种子。

旧固定基础表迁走之后，新的比赛库也需要这 9 个标准类型。定义来自项目内置的
``default_schema.json``，不再依赖任何固定 Django 模型。
"""

from __future__ import annotations

import json
from pathlib import Path

from django.db import transaction

from . import dataschema_storage as storage
from .dataschema import publish_type, validate_attrs_schema
from .models import DataModelField, DataModelRelationType, DataModelType


SCHEMA_FILE = Path(__file__).with_name('default_schema.json')


def load_default_schema() -> dict:
    with SCHEMA_FILE.open(encoding='utf-8') as handle:
        return json.load(handle)


def seed_default_schema(*, user=None, publish: bool = True) -> dict:
    """创建缺失的默认类型、字段与关系，不覆盖已有定义。幂等。"""
    schema = load_default_schema()
    report = {
        'typesCreated': [],
        'typesExisting': [],
        'fieldsCreated': 0,
        'relationsCreated': 0,
        'published': [],
        'warnings': [],
    }
    dirty: set[int] = set()
    # 种子写入经路由落比赛库：事务必须开在同一连接上，否则失败残留半套类型
    from apps.common.context import get_competition_alias

    with transaction.atomic(using=get_competition_alias() or 'default'):
        types: dict[str, DataModelType] = {}
        for spec in schema.get('types', []):
            key = spec['key']
            type_obj = DataModelType.objects.filter(key=key).first()
            if type_obj is None:
                type_obj = DataModelType.objects.create(
                    key=key, name=spec['name'],
                    description=spec.get('description') or '',
                    icon=spec.get('icon') or '',
                    source=DataModelType.Source.LEGACY,
                )
                report['typesCreated'].append(key)
                dirty.add(type_obj.pk)
            else:
                report['typesExisting'].append(key)
            types[key] = type_obj
            for field_spec in spec.get('fields', []):
                if type_obj.fields.filter(key=field_spec['key']).exists():
                    continue
                DataModelField.objects.create(
                    type=type_obj,
                    key=field_spec['key'],
                    name=field_spec['name'],
                    field_type=field_spec.get('fieldType') or 'TEXT',
                    unit=field_spec.get('unit') or '',
                    required=bool(field_spec.get('required', False)),
                    is_unique=bool(field_spec.get('unique', False)),
                    default_value=field_spec.get('defaultValue'),
                    options=field_spec.get('options') or [],
                    description=field_spec.get('description') or '',
                    sort_order=int(field_spec.get('sortOrder') or 0),
                    is_active=True,
                )
                report['fieldsCreated'] += 1
                dirty.add(type_obj.pk)
            # 动态记录现在按字段分栏存储：类型表创建 + (缺失的)字段列补齐
            storage.ensure_type_storage(type_obj)

        for spec in schema.get('relations', []):
            if DataModelRelationType.objects.filter(key=spec['key']).exists():
                continue
            if spec.get('fromTypeKey') not in types or spec.get('toTypeKey') not in types:
                report['warnings'].append(f'跳过关系 {spec["key"]}：类型未定义')
                continue
            DataModelRelationType.objects.create(
                key=spec['key'],
                name=spec['name'],
                from_type_key=spec['fromTypeKey'],
                to_type_key=spec['toTypeKey'],
                cardinality=spec.get('cardinality') or 'many_to_many',
                attrs_schema=validate_attrs_schema(spec.get('attrsSchema') or []),
                description=spec.get('description') or '',
            )
            report['relationsCreated'] += 1
            for key in (spec['fromTypeKey'], spec['toTypeKey']):
                if key in types:
                    dirty.add(types[key].pk)

        if publish:
            for type_id in sorted(dirty):
                type_obj = DataModelType.objects.get(pk=type_id)
                publish_type(type_obj, user=user)
                report['published'].append(type_obj.key)
    return report
