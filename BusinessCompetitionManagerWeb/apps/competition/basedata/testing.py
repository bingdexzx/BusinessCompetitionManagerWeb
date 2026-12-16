"""动态基础数据的测试夹具：默认 schema、记录和关系。"""

from __future__ import annotations

from . import dataschema as svc
from .dataschema_seed import seed_default_schema
from .models import DataModelRecord, DataModelRelationType, DataModelType


def seed_schema() -> None:
    """给当前比赛测试库写入 9 个默认动态类型。"""
    seed_default_schema(publish=False)


def make_record(type_key: str, name: str, **data):
    type_obj = DataModelType.objects.get(key=type_key)
    return svc.create_record(type_obj, {'name': name, 'data': data})


def link(relation_key: str, from_record: DataModelRecord,
         to_record: DataModelRecord, attrs: dict | None = None):
    relation_type = DataModelRelationType.objects.get(key=relation_key)
    return svc.create_relation_link(relation_type, from_record, to_record, attrs or {})
