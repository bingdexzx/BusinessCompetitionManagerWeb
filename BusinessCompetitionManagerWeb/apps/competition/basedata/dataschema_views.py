"""数据管理动态建模 API。

只处理数据管理（目录数据）的类型/字段/记录/关系，不动公司、合同、财年。
读取权限：本比赛成员；写入权限：系统超级管理员（与基础数据写权限一致）。
"""

from __future__ import annotations

import json

from django.conf import settings
from django.db.models import Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import can_manage_competition, can_read_competition

from . import dataschema as svc
from . import dataschema_config
from . import dataschema_data_transfer
from . import dataschema_import
from . import dataschema_storage as storage
from .models import (
    DataModelField, DataModelRecord, DataModelRelation, DataModelRelationType,
    DataModelType,
)
from apps.common.errors import api_error


def _error(message, code=400, details=''):
    return api_error(message, code, details)


def _member(request, cid):
    return can_read_competition(request.user, cid)


def _manager(request, cid):
    return can_manage_competition(request.user, cid)


def _type(pk):
    return DataModelType.objects.filter(pk=pk).first()


def _field(pk):
    return DataModelField.objects.select_related('type').filter(pk=pk).first()


def _record(pk):
    return DataModelRecord.objects.select_related('type').filter(pk=pk).first()


def _relation_type(pk):
    return DataModelRelationType.objects.filter(pk=pk).first()


def _relation(pk):
    return DataModelRelation.objects.select_related(
        'relation_type', 'from_object', 'to_object').filter(pk=pk).first()


def _conflict_or_bad(exc):
    code = 409 if isinstance(exc, svc.DataSchemaConflict) else 400
    return _error(str(exc), code)


def _type_detail(type_obj):
    data = svc.serialize_type(type_obj, with_fields=True)
    names = svc.type_name_map()
    relations = DataModelRelationType.objects.filter(
        Q(from_type_key=type_obj.key) | Q(to_type_key=type_obj.key)
    ).order_by('id')
    data['relations'] = [svc.serialize_relation_type(r, names) for r in relations]
    return data


class DataModelTypeListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        active_only = str(request.query_params.get('activeOnly', '') or '').lower() in (
            '1', 'true', 'yes')
        qs = DataModelType.objects.all().order_by('id')
        if active_only:
            qs = qs.filter(is_active=True)
        return Response({
            'items': [svc.serialize_type(t) for t in qs],
            'total': qs.count(),
        })

    def post(self, request, cid):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        try:
            type_obj = svc.create_type(request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_type(type_obj, with_fields=True), status=201)


class DataModelTypeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        return Response(_type_detail(type_obj))

    def patch(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        try:
            type_obj = svc.update_type(
                type_obj, request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(_type_detail(type_obj))

    def delete(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        try:
            svc.delete_type(type_obj)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response({'ok': True})


class DataModelPublishView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        try:
            version = svc.publish_type(type_obj, user=request.user)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        type_obj.refresh_from_db()
        return Response({
            'ok': True,
            'schemaVersion': type_obj.schema_version,
            'versionId': version.pk,
            'publishedAt': type_obj.published_at,
        })


class DataModelTypeFieldsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        return Response([
            svc.serialize_field(f) for f in type_obj.fields.all()
        ])

    def post(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        try:
            field_obj = svc.create_field(
                type_obj, request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_field(field_obj), status=201)


class DataModelFieldDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        field_obj = _field(pk)
        if field_obj is None:
            return _error('字段不存在', 404)
        try:
            field_obj = svc.update_field(
                field_obj, request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_field(field_obj))

    def delete(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        field_obj = _field(pk)
        if field_obj is None:
            return _error('字段不存在', 404)
        try:
            svc.delete_field(field_obj)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response({'ok': True})


class DataModelRecordListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        qs = DataModelRecord.objects.filter(type=type_obj).select_related('type')
        q = (request.query_params.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        # 支持简单字段精确过滤：?filter.<fieldKey>=value（查物理列）
        conditions = {}
        for key, raw in request.query_params.items():
            if not key.startswith('filter.'):
                continue
            field_key = key[len('filter.'):]
            field_obj = type_obj.fields.filter(key=field_key).first()
            if field_obj is None:
                continue
            try:
                value = svc.coerce_value(
                    field_obj.field_type, raw, field_obj.options,
                    label=f'筛选「{field_obj.name}」')
            except svc.DataSchemaError:
                continue
            conditions[field_key] = value
        if conditions:
            qs = qs.filter(pk__in=storage.filter_record_ids(type_obj, conditions))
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
        links_by_record = svc.outgoing_links_for_records(rows)
        return Response({
            'items': [
                svc.serialize_record(r, links=links_by_record.get(r.pk, []))
                for r in rows
            ],
            'total': total, 'page': page, 'pageSize': page_size,
        })

    def post(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        try:
            record = svc.create_record(
                type_obj, request.data if isinstance(request.data, dict) else {},
                user=request.user)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_record(record), status=201)


class DataModelRecordDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        record = _record(pk)
        if record is None:
            return _error('记录不存在', 404)
        return Response(svc.serialize_record(record))

    def patch(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        record = _record(pk)
        if record is None:
            return _error('记录不存在', 404)
        try:
            record = svc.update_record(
                record, request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_record(record))

    def delete(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        record = _record(pk)
        if record is None:
            return _error('记录不存在', 404)
        svc.delete_record(record)
        return Response({'ok': True})


class DataModelRecordLinksView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        record = _record(pk)
        if record is None:
            return _error('记录不存在', 404)
        return Response({'items': svc.links_for_record(record)})

    def post(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        record = _record(pk)
        if record is None:
            return _error('记录不存在', 404)
        payload = request.data if isinstance(request.data, dict) else {}
        relation_type = _relation_type(payload.get('relationTypeId'))
        if relation_type is None:
            return _error('关系定义不存在', 404)
        from_id = payload.get('fromRecordId', record.pk)
        to_id = payload.get('toRecordId')
        try:
            from_id = int(from_id)
            to_id = int(to_id)
        except (TypeError, ValueError):
            return _error('fromRecordId / toRecordId 必填且为整数')
        from_record = _record(from_id)
        to_record = _record(to_id)
        if from_record is None or to_record is None:
            return _error('关联记录不存在', 404)
        try:
            link = svc.create_relation_link(
                relation_type, from_record, to_record, payload.get('attrs') or {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_relation(link), status=201)


class DataModelRelationTypeListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        qs = DataModelRelationType.objects.all().order_by('id')
        type_key = (request.query_params.get('typeKey') or '').strip()
        if type_key:
            qs = qs.filter(Q(from_type_key=type_key) | Q(to_type_key=type_key))
        names = svc.type_name_map()
        return Response({
            'items': [svc.serialize_relation_type(r, names) for r in qs],
            'total': qs.count(),
        })

    def post(self, request, cid):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        try:
            relation_type = svc.create_relation_type(
                request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        names = svc.type_name_map()
        return Response(svc.serialize_relation_type(relation_type, names), status=201)


class DataModelRelationTypeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        relation_type = _relation_type(pk)
        if relation_type is None:
            return _error('关系定义不存在', 404)
        return Response(svc.serialize_relation_type(relation_type, svc.type_name_map()))

    def patch(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        relation_type = _relation_type(pk)
        if relation_type is None:
            return _error('关系定义不存在', 404)
        try:
            relation_type = svc.update_relation_type(
                relation_type, request.data if isinstance(request.data, dict) else {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_relation_type(relation_type, svc.type_name_map()))

    def delete(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        relation_type = _relation_type(pk)
        if relation_type is None:
            return _error('关系定义不存在', 404)
        try:
            svc.delete_relation_type(relation_type)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response({'ok': True})


class DataModelRelationTypeLinksView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _member(request, cid):
            return _error('仅比赛成员可操作', 403)
        relation_type = _relation_type(pk)
        if relation_type is None:
            return _error('关系定义不存在', 404)
        return Response({'items': svc.links_for_relation_type(relation_type)})

    def post(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        relation_type = _relation_type(pk)
        if relation_type is None:
            return _error('关系定义不存在', 404)
        payload = request.data if isinstance(request.data, dict) else {}
        try:
            from_id = int(payload.get('fromRecordId'))
            to_id = int(payload.get('toRecordId'))
        except (TypeError, ValueError):
            return _error('fromRecordId / toRecordId 必填且为整数')
        from_record = _record(from_id)
        to_record = _record(to_id)
        if from_record is None or to_record is None:
            return _error('关联记录不存在', 404)
        try:
            link = svc.create_relation_link(
                relation_type, from_record, to_record, payload.get('attrs') or {})
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(svc.serialize_relation(link), status=201)


class DataModelLinkDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        link = _relation(pk)
        if link is None:
            return _error('关系数据不存在', 404)
        svc.delete_relation_link(link)
        return Response({'ok': True})


def _json_payload(request, kind: str):
    """从 multipart ``file``（.json）或 JSON 请求体解析数据；失败返回错误响应。"""
    upload = request.FILES.get('file')
    if upload is not None:
        if upload.size > settings.UPLOAD_MAX_BYTES:
            return None, _error(
                f'文件过大，上限 {settings.UPLOAD_MAX_BYTES // 1024 // 1024}MB')
        if not (upload.name or '').lower().endswith('.json'):
            return None, _error(f'仅支持 .json {kind}')
        try:
            payload = json.loads(upload.read().decode('utf-8-sig'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, _error(f'{kind}不是有效的 JSON')
        return payload, None
    if request.content_type and 'application/json' in request.content_type.lower():
        return request.data, None
    return None, _error(f'请上传{kind}')


class DataModelConfigExportView(APIView):
    """GET .../data-model/config/export：导出类型、字段和关系定义（不含记录）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        return Response(dataschema_config.export_config())


class DataModelConfigImportView(APIView):
    """POST .../data-model/config/import：合并导入数据建模配置。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        payload, error = _json_payload(request, '数据建模配置文件')
        if error is not None:
            return error
        try:
            report = dataschema_config.import_config(payload)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(report)


class DataModelDataExportView(APIView):
    """GET .../data-model/data/export：导出全部类型的记录与关系链接。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        return Response(dataschema_data_transfer.export_data_file())


class DataModelDataImportView(APIView):
    """POST .../data-model/data/import：导入数据文件（记录 + 关系链接）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        payload, error = _json_payload(request, '数据文件')
        if error is not None:
            return error
        try:
            report = dataschema_data_transfer.import_data_file(payload)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(report)


class DataModelImportView(APIView):
    """POST .../data-model/types/{id}/import：上传 CSV/XLSX 导入动态数据。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid, pk):
        if not _manager(request, cid):
            return _error('没有权限执行此操作', 403)
        type_obj = _type(pk)
        if type_obj is None:
            return _error('数据类型不存在', 404)
        upload = request.FILES.get('file')
        if upload is None:
            return _error('请上传 CSV 或 XLSX 文件')
        if upload.size > settings.UPLOAD_MAX_BYTES:
            return _error(
                f'文件过大，上限 {settings.UPLOAD_MAX_BYTES // 1024 // 1024}MB')
        name = (upload.name or '').lower()
        if not name.endswith(('.csv', '.xlsx')):
            return _error('仅支持 .csv / .xlsx 文件')
        create_fields = str(request.data.get('createFields', 'true') or '').lower() in (
            '1', 'true', 'yes', 'on')
        try:
            report = dataschema_import.import_records(
                type_obj, file_name=upload.name, content=upload.read(),
                create_fields=create_fields, user=request.user)
        except svc.DataSchemaError as exc:
            return _conflict_or_bad(exc)
        return Response(report, status=201)
