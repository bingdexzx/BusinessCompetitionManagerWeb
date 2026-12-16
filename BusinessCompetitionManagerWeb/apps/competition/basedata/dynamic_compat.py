"""旧基础数据 HTTP 接口的动态兼容读取层（只读）。

工具页、合同工作台的输入下拉、区域需求的产品下拉仍使用
``/basedata/{table}`` 的旧接口形状。旧固定模型已移除，本模块用动态类型
数据重新组装这些响应；写操作统一回到动态数据接口。
"""

from __future__ import annotations

from django.conf import settings
from django.db.models import Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import can_read_competition

from . import dataschema as svc
from . import dataschema_storage as storage
from .models import DataModelObject, DataModelRecord, DataModelRelation, DataModelType

COMPAT_TABLES = (
    'fuels', 'warehouses', 'vehicles', 'materials', 'products', 'parts',
    'infrastructures', 'tech_nodes', 'production_lines',
)
COMPAT_SET = set(COMPAT_TABLES)

# 旧前端关联字段 → 动态关系键
NESTED_RELATIONS = {
    'products': {
        'parts': ('products.parts', 'parts', 'partId', 'partName', ('ratio',)),
        'techRequirements': (
            'products.techRequirements', 'tech_nodes', 'techNodeId', 'techNodeName', ()),
    },
    'parts': {
        'materials': ('parts.materials', 'materials', 'materialId', 'materialName', ('ratio',)),
        'techRequirements': (
            'parts.techRequirements', 'tech_nodes', 'techNodeId', 'techNodeName', ()),
    },
    'tech_nodes': {
        'prerequisites': (
            'tech_nodes.prerequisites', 'tech_nodes', 'prerequisiteId', 'prerequisiteName', ()),
    },
}


def api_name(key: str) -> str:
    parts = str(key or '').split('_')
    if len(parts) == 1:
        return key
    return parts[0] + ''.join(part[:1].upper() + part[1:] for part in parts[1:])


def _error(message, code=400, details=''):
    return Response({'code': code, 'message': message, 'details': details}, status=code)


def _type(table: str) -> DataModelType | None:
    return DataModelType.objects.filter(key=table).first()


def _objects_for(records) -> dict[int, DataModelObject]:
    ids = [record.pk for record in records]
    if not ids:
        return {}
    return {
        obj.ref_id: obj for obj in DataModelObject.objects.filter(
            kind=DataModelObject.Kind.RECORD, ref_id__in=ids)
    }


def _relation_items(record, obj, spec, link_cache) -> list:
    relation_key, target_type, id_api, name_api, extra_fields = spec
    if obj is None:
        return []
    links = link_cache.get((record.pk, relation_key))
    if links is None:
        links = list(
            DataModelRelation.objects.filter(
                relation_type__key=relation_key, from_object=obj)
            .select_related('to_object', 'relation_type').order_by('id')
        )
        link_cache[(record.pk, relation_key)] = links
    target_ids = [
        link.to_object.ref_id for link in links
        if link.to_object.kind == DataModelObject.Kind.RECORD]
    names = dict(
        DataModelRecord.objects.filter(
            type__key=target_type, pk__in=target_ids).values_list('id', 'name')
    ) if target_ids else {}
    items = []
    for link in links:
        if link.to_object.kind != DataModelObject.Kind.RECORD:
            continue
        target_id = link.to_object.ref_id
        item = {
            'id': link.pk,
            id_api: target_id,
            name_api: names.get(target_id),
        }
        attrs = link.attrs or {}
        for extra in extra_fields:
            item[extra] = attrs.get(extra)
        items.append(item)
    return items


def serialize_record(record, type_obj, objects, link_cache) -> dict:
    data = {
        'id': record.pk,
        'name': record.name,
        'createdAt': record.created_at.isoformat(),
        'updatedAt': record.updated_at.isoformat(),
    }
    for field in type_obj.fields.all():
        if not field.is_active:
            continue
        data[api_name(field.key)] = (record.data or {}).get(field.key)
    if type_obj.key == 'vehicles':
        # 兼容旧字段 fuelId：取 vehicles.fuel 关联
        obj = objects.get(record.pk)
        fuel_items = _relation_items(
            record, obj, ('vehicles.fuel', 'fuels', 'fuelId', 'fuelName', ()),
            link_cache)
        data['fuelId'] = fuel_items[0]['fuelId'] if fuel_items else None
    relations = {}
    for key, spec in NESTED_RELATIONS.get(type_obj.key, {}).items():
        relations[key] = _relation_items(
            record, objects.get(record.pk), spec, link_cache)
    data['relations'] = relations
    return data


class DynamicCompatListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, table):
        if not can_read_competition(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        if table not in COMPAT_SET:
            return _error('未知数据表', 404, table)
        type_obj = _type(table)
        if type_obj is None:
            return _error('动态数据类型未初始化', 404, table)
        qs = DataModelRecord.objects.filter(type=type_obj)
        keyword = (request.query_params.get('q') or '').strip()
        if keyword:
            qs = qs.filter(Q(name__icontains=keyword) | Q(code__icontains=keyword))
        try:
            page = max(int(request.query_params.get('page', 1) or 1), 1)
            page_size = min(max(int(
                request.query_params.get('pageSize', settings.BASEDATA_PAGE_SIZE)
                or settings.BASEDATA_PAGE_SIZE), 1), settings.BASEDATA_PAGE_SIZE_MAX)
        except (TypeError, ValueError):
            return _error('分页参数无效')
        total = qs.count()
        rows = list(
            qs.order_by('-updated_at', '-id')[(page - 1) * page_size:page * page_size])
        storage.attach_record_data(rows)
        objects = _objects_for(rows)
        link_cache = {}
        return Response({
            'items': [serialize_record(row, type_obj, objects, link_cache) for row in rows],
            'total': total, 'page': page, 'pageSize': page_size,
        })

    def post(self, request, cid, table):
        return _error('旧固定数据接口已改为只读，请使用动态数据接口维护数据', 410)


class DynamicCompatDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, table, pk):
        if not can_read_competition(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        if table not in COMPAT_SET:
            return _error('未知数据表', 404, table)
        type_obj = _type(table)
        if type_obj is None:
            return _error('动态数据类型未初始化', 404, table)
        record = DataModelRecord.objects.filter(type=type_obj, pk=pk).first()
        if record is None:
            return _error('记录不存在', 404)
        objects = _objects_for([record])
        return Response(serialize_record(record, type_obj, objects, {}))

    def patch(self, request, cid, table, pk):
        return _error('旧固定数据接口已改为只读，请使用动态数据接口维护数据', 410)

    def delete(self, request, cid, table, pk):
        return _error('旧固定数据接口已改为只读，请使用动态数据接口维护数据', 410)
