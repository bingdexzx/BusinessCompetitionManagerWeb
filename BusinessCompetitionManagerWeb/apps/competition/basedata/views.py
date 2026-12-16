"""基础数据管理 API（数据管理页）。

路由：/basedata/{table}（GET/POST）、/basedata/{table}/{id}（GET/PATCH/DELETE）、.../{id}/impact；
此模块现在只维护地图四表（map_node_types|path_types|map_nodes|map_edges）。
旧固定基础数据（原料/零件/产品/燃料等）改由动态数据接口维护；
`/basedata/{旧表名}` 的兼容只读 GET 由 dynamic_compat 从动态类型组装，供工具箱和合同下拉继续使用。
行字段 camelCase，Decimal(60,4) 金额输出为数值；GET 带 relations，POST/PATCH 可提交嵌套 relations 整体替换。
权限：读=本比赛成员，写=can_manage_competition；错误响应 {code, message, details}。
"""

from django.conf import settings

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import can_manage_competition, can_read_competition
from apps.common.context import get_competition_alias
from apps.common.tempdirs import temporary_dir


def _f(api, field, kind, **kw):
    return dict(api=api, field=field, kind=kind, **kw)


TABLES = {
    'map_node_types': {
        'model': 'MapNodeType', 'label': '地图节点类型',
        'fields': [
            _f('name', 'name', 'char'),
            _f('description', 'description', 'text'),
            _f('color', 'color', 'char'),
        ],
        'required': ['name'],
    },
    'path_types': {
        'model': 'PathType', 'label': '路径类型',
        'fields': [
            _f('name', 'name', 'char'),
            _f('description', 'description', 'text'),
            _f('color', 'color', 'char'),
        ],
        'required': ['name'],
    },
    'map_nodes': {
        'model': 'MapNode', 'label': '地图节点',
        'fields': [
            _f('name', 'name', 'char'),
            _f('region', 'region', 'char'),
            _f('nodeTypeId', 'node_type', 'fk', target='MapNodeType'),
            _f('x', 'x', 'float'),
            _f('y', 'y', 'float'),
        ],
        'required': ['name', 'nodeTypeId'],
    },
    'map_edges': {
        'model': 'MapEdge', 'label': '地图边',
        'fields': [
            _f('fromNodeId', 'from_node', 'fk', target='MapNode'),
            _f('toNodeId', 'to_node', 'fk', target='MapNode'),
            _f('distance', 'distance', 'float'),
            _f('path', 'path', 'json'),
            _f('pathTypeId', 'path_type', 'fk', target='PathType'),
        ],
        'required': ['fromNodeId', 'toNodeId', 'pathTypeId'],
    },
}

# 关联内嵌定义：assoc=关联模型，parent/target=指向本行/目标主数据的外键，
# out=额外读出字段（ratio），names=目标主数据名称字段。
RELATIONS = {
    'map_nodes': {
        'edgesCount': {'kind': 'count'},
    },
}

# 删除影响：(kind, label, 取数函数, 是否外部引用)；外部引用即 removable=False，
# 指引用行归属其他主数据（如 map_node 被 map_edges 引用）。


def _impact_map_node_types(pk):
    from .models import MapEdge, MapNode
    node_count = MapNode.objects.filter(node_type_id=pk).count()
    edge_count = (
        MapEdge.objects.filter(from_node__node_type_id=pk).count()
        + MapEdge.objects.filter(to_node__node_type_id=pk).count()
    )
    return [
        ('map_nodes', '下属地图节点（含其关联地图边）', node_count, True),
        ('map_edges', '关联的地图边', edge_count, True),
    ]


def _impact_path_types(pk):
    from .models import MapEdge
    return [
        ('map_edges', '使用该类型的地图边', MapEdge.objects.filter(path_type_id=pk).count(), True),
    ]


def _impact_map_nodes(pk):
    from .models import MapEdge
    return [('map_edges', '关联的地图边',
             MapEdge.objects.filter(Q(from_node_id=pk) | Q(to_node_id=pk)).count(), True)]


def _impact_map_edges(pk):
    # 地图边不被其他主数据引用，可直接删除
    return []


def _emit_basedata(cid, action='updated'):
    """地图表写入后广播 + 失效列表缓存（emit 内部会 bump 'basedata' 命名空间），
    否则 20s 列表缓存读到旧值、其他端页面不刷新。"""
    from apps.common.broadcast import emit_resource_changed_after_commit

    emit_resource_changed_after_commit(cid, 'basedata', action, {'reason': 'basedata'})


# 列表搜索字段（GET ?q= 按这些列 icontains）；地图边无名称列，按端点/路径类型名搜
SEARCH_FIELDS = {
    'map_node_types': ['name', 'description'],
    'path_types': ['name', 'description'],
    'map_nodes': ['name', 'region'],
    'map_edges': ['from_node__name', 'to_node__name', 'path_type__name'],
}

# 删除影响：(kind, label, count, hard)；hard=True 表示存在外部引用（removable=False）
IMPACTS = {
    'map_node_types': _impact_map_node_types,
    'path_types': _impact_path_types,
    'map_nodes': _impact_map_nodes,
    'map_edges': _impact_map_edges,
}


def _error(message, code=400, details=''):
    """统一业务错误响应（{code, message, details}，中文）。"""
    return Response({'code': code, 'message': message, 'details': details}, status=code)


def _require_member(user, cid):
    """读权限：本比赛成员（系统超级管理员恒通过）——实现在 apps.common.authority。"""
    return can_read_competition(user, cid)


def _model_for(table):
    spec = TABLES.get(table)
    if spec is None:
        return None, None
    from django.apps import apps as django_apps
    return django_apps.get_model('basedata', spec['model']), spec


def _db_alias():
    return get_competition_alias() or 'default'


def _decimal_out(value):
    """Decimal(60,4) 金额输出为数值。"""
    return None if value is None else float(value)


def _field_out(row, fdef):
    if fdef['kind'] == 'fk':
        return getattr(row, fdef['field'] + '_id')
    value = getattr(row, fdef['field'])
    if fdef['kind'] == 'decimal':
        return _decimal_out(value)
    return value


def _serialize_relations_many(rows, table):
    """批量构造 relations（列表/详情共用，避免 N+1）。"""
    from django.apps import apps as django_apps

    result = {row.pk: {} for row in rows}
    rel_spec = RELATIONS.get(table, {})
    ids = [row.pk for row in rows]
    if not ids:
        return result

    for key, spec in rel_spec.items():
        if spec.get('kind') == 'count':
            from .models import MapEdge
            counts = dict.fromkeys(ids, 0)
            for edge in MapEdge.objects.filter(
                Q(from_node_id__in=ids) | Q(to_node_id__in=ids)
            ).only('from_node_id', 'to_node_id'):
                if edge.from_node_id in counts:
                    counts[edge.from_node_id] += 1
                if edge.to_node_id in counts and edge.to_node_id != edge.from_node_id:
                    counts[edge.to_node_id] += 1
            for pk in ids:
                result[pk][key] = counts[pk]
            continue

        assoc_model = django_apps.get_model('basedata', spec['assoc'])
        target_model = django_apps.get_model('basedata', spec['target_model'])
        parent_field, target_field = spec['parent'], spec['target']
        target_api = next(k for k, v in spec['writable'].items() if v == target_field)
        assocs = list(assoc_model.objects.filter(
            **{f'{parent_field}_id__in': ids},
        ).order_by('id'))
        target_ids = {getattr(a, target_field + '_id') for a in assocs}
        names = dict(target_model.objects.filter(pk__in=target_ids)
                     .values_list('id', 'name')) if target_ids else {}
        grouped = {pk: [] for pk in ids}
        for a in assocs:
            item = {
                'id': a.pk,
                target_api: getattr(a, target_field + '_id'),
                spec['name_field']: names.get(getattr(a, target_field + '_id')),
            }
            for extra in spec['extra']:
                item[extra] = getattr(a, extra)
            grouped[getattr(a, parent_field + '_id')].append(item)
        for pk in ids:
            result[pk][key] = grouped[pk]
    return result


def _serialize_many(rows, table):
    spec = TABLES[table]
    rels = _serialize_relations_many(rows, table)
    items = []
    for row in rows:
        data = {'id': row.pk}
        for fdef in spec['fields']:
            data[fdef['api']] = _field_out(row, fdef)
        data['createdAt'] = row.created_at
        data['updatedAt'] = row.updated_at
        data['relations'] = rels.get(row.pk, {})
        items.append(data)
    return items


def _coerce_value(fdef, value):
    """API 值 → 模型值；失败抛 ValueError（中文消息）。"""
    kind = fdef['kind']
    if value is None:
        return None
    if kind in ('char', 'text'):
        if not isinstance(value, str):
            value = str(value)
        return value
    if kind == 'json':
        if not isinstance(value, (list, dict)):
            raise ValueError(f"{fdef['api']} 需要数组或对象")
        return value
    if kind == 'int':
        try:
            fval = float(value)
            ival = int(fval)
            if fval != ival:
                raise ValueError
            return ival
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{fdef['api']} 不是整数") from None
    if kind == 'float':
        try:
            fval = float(value)
            if fval != fval or fval in (float('inf'), float('-inf')):
                raise ValueError
            return fval
        except (TypeError, ValueError):
            raise ValueError(f"{fdef['api']} 不是数值") from None
    if kind == 'decimal':
        try:
            dval = Decimal(str(value))
            if not dval.is_finite():
                raise ValueError
            return dval
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError(f"{fdef['api']} 不是有效金额") from None
    if kind == 'fk':
        try:
            ivalue = int(value)
            if ivalue <= 0:
                raise ValueError
            return ivalue
        except (TypeError, ValueError):
            raise ValueError(f"{fdef['api']} 不是有效 ID") from None
    raise ValueError(f"{fdef['api']} 类型未知")


def _apply_payload(row, spec, payload, creating):
    """把 API 字段写入模型实例；返回错误列表（中文）。"""
    from django.apps import apps as django_apps

    errors = []
    for fdef in spec['fields']:
        api = fdef['api']
        if api not in payload:
            if creating and api in spec['required']:
                errors.append(f'{api} 必填')
            continue
        try:
            value = _coerce_value(fdef, payload[api])
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if value is None:
            if api in spec['required']:
                errors.append(f'{api} 不能为空')
            else:
                setattr(row, fdef['field'] + ('_id' if fdef['kind'] == 'fk' else ''), None)
            continue
        if fdef['kind'] in ('char', 'text'):
            max_length = getattr(
                type(row)._meta.get_field(fdef['field']), 'max_length', None)
            if max_length and len(value) > max_length:
                errors.append(f'{api} 超长（最多 {max_length} 字符）')
                continue
            if fdef['kind'] == 'char' and api in spec['required'] and not value.strip():
                errors.append(f'{api} 不能为空')
                continue
        if fdef['kind'] == 'fk':
            target_model = django_apps.get_model('basedata', fdef['target'])
            if not target_model.objects.filter(pk=value).exists():
                errors.append(f"{api} 指向的{TABLES_BY_MODEL[fdef['target']]['label']}不存在")
                continue
            setattr(row, fdef['field'] + '_id', value)
            continue
        setattr(row, fdef['field'], value)
    return errors


TABLES_BY_MODEL = {spec['model']: spec for spec in TABLES.values()}


def _relation_items(payload, key):
    """取关联数组：优先嵌套 relations.<key>，兼容平铺同名数组（别名）。"""
    rels = payload.get('relations')
    if isinstance(rels, dict) and key in rels:
        return rels[key]
    if key in payload:
        return payload[key]
    return None


def _replace_relations(row, table, payload):
    """关联整体替换（upsert by id）：带 id 更新、无 id 新增、缺失删除；须在事务内调用（校验失败/唯一
    冲突即抛 _ValidationAbort 回滚）。
    """
    from django.apps import apps as django_apps

    rel_spec = RELATIONS.get(table, {})
    rels = payload.get('relations')
    if rels is not None and not isinstance(rels, dict):
        return ['relations 应为对象']
    if isinstance(rels, dict):
        unknown = set(rels) - set(rel_spec)
        if unknown:
            return [f"relations 含未知关联：{'、'.join(sorted(unknown))}"]

    for key, spec in rel_spec.items():
        if spec.get('kind') == 'count':
            continue
        items = _relation_items(payload, key)
        if items is None:
            continue
        if not isinstance(items, list):
            return [f'{key} 应为数组']

        assoc_model = django_apps.get_model('basedata', spec['assoc'])
        target_model = django_apps.get_model('basedata', spec['target_model'])
        target_label = TABLES_BY_MODEL[spec['target_model']]['label']
        parent_field, target_field = spec['parent'], spec['target']
        existing = list(assoc_model.objects.filter(**{parent_field: row.pk}))
        by_id = {a.pk: a for a in existing}

        errors, pending, seen_ids, seen_targets = [], [], set(), set()
        for i, item in enumerate(items):
            prefix = f'{key}[{i}]'
            item_errors = []
            if not isinstance(item, dict):
                errors.append(f'{prefix} 应为对象')
                continue
            assoc = None
            if item.get('id') is not None:
                try:
                    assoc = by_id.get(int(item['id']))
                except (TypeError, ValueError):
                    assoc = None
                if assoc is None:
                    errors.append(f"{prefix} 关联记录不存在（id={item.get('id')}）")
                    continue
                if assoc.pk in seen_ids:
                    errors.append(f'{prefix} id 重复')
                    continue
                seen_ids.add(assoc.pk)
            # 目标外键：带 id 更新时可缺省（保持原值）
            target_id = getattr(assoc, target_field + '_id') if assoc is not None else None
            for api_key, model_field in spec['writable'].items():
                if model_field != target_field or api_key not in item:
                    continue
                try:
                    target_id = int(item[api_key])
                except (TypeError, ValueError):
                    item_errors.append(f'{prefix}.{api_key} 不是有效 ID')
            if assoc is None:
                for req in spec['create_required']:
                    if item.get(req) in (None, ''):
                        item_errors.append(f'{prefix}.{req} 必填')
            for extra in spec['extra']:
                if assoc is not None and extra in item and item[extra] is not None:
                    try:
                        float(item[extra])
                    except (TypeError, ValueError):
                        item_errors.append(f'{prefix}.{extra} 不是数值')
            if target_id is None and not item_errors:
                item_errors.append(f'{prefix} 目标引用不能为空')
            elif target_id is not None and not item_errors:
                if not target_model.objects.filter(pk=target_id).exists():
                    item_errors.append(f'{prefix} 指向的{target_label}不存在（id={target_id}）')
                elif target_id in seen_targets:
                    item_errors.append(f'{prefix} 与其他关联指向同一{target_label}')
            if item_errors:
                errors.extend(item_errors)
                continue
            seen_targets.add(target_id)
            pending.append((assoc, target_id, item))
        if errors:
            return errors

        # ---- 落库阶段：先删缺失，再 upsert（整体替换语义）
        for a in existing:
            if a.pk not in seen_ids:
                a.delete()
        for assoc, target_id, item in pending:
            if assoc is None:
                assoc = assoc_model(**{parent_field + '_id': row.pk})
            setattr(assoc, target_field + '_id', target_id)
            for extra in spec['extra']:
                if extra in item and item[extra] is not None:
                    setattr(assoc, extra, float(item[extra]))
            try:
                assoc.save()
            except IntegrityError:
                # 唯一冲突（重复关联/互换更新中间态）：中止回滚
                raise _ValidationAbort(f'{key} 关联冲突（重复或与现有关联互换）') from None
    return []


class BasedataTableView(APIView):
    """GET 列表（?page&pageSize&q）；POST 新增（可带 relations 嵌套）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, table):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        model, spec = _model_for(table)
        if model is None:
            return _error('未知数据表', 404, table)
        qs = model.objects.all()
        keyword = (request.query_params.get('q') or '').strip()
        if keyword:
            fields = SEARCH_FIELDS.get(table) or ['name']
            condition = Q()
            for f in fields:
                condition |= Q(**{f'{f}__icontains': keyword})
            if table == 'map_edges' and keyword.isdigit():
                condition |= Q(pk=int(keyword))
            qs = qs.filter(condition)
        if table == 'map_nodes':
            # 只取某类节点（如「城市点位」），合同下拉选项用
            node_type = (request.query_params.get('nodeType') or '').strip()
            if node_type:
                qs = qs.filter(node_type__name=node_type)
        try:
            page = max(int(request.query_params.get('page', 1) or 1), 1)
            page_size = min(
                max(int(request.query_params.get('pageSize', settings.BASEDATA_PAGE_SIZE)
                    or settings.BASEDATA_PAGE_SIZE), 1),
                settings.BASEDATA_PAGE_SIZE_MAX)
        except (TypeError, ValueError):
            return _error('分页参数无效')
        # 数据管理/合同下拉都走这个接口，读多写少：按查询参数缓存 20s；
        # 写入（basedata/files 广播）会 bump 命名空间。
        from apps.common.cache import remember

        node_type = (request.query_params.get('nodeType') or '').strip()
        cache_parts = (cid, table, keyword, node_type, page, page_size)

        def build_page():
            total = qs.count()
            rows = list(
                qs.order_by('-updated_at', '-id')[(page - 1) * page_size: page * page_size])
            return {
                'items': _serialize_many(rows, table),
                'total': total, 'page': page, 'pageSize': page_size,
            }

        return Response(remember(
            'basedata', cache_parts, build_page, timeout=settings.CACHE_TTL_BASEDATA))

    def post(self, request, cid, table):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        model, spec = _model_for(table)
        if model is None:
            return _error('未知数据表', 404, table)
        payload = request.data if isinstance(request.data, dict) else {}
        row = model()
        errors = _apply_payload(row, spec, payload, creating=True)
        if errors:
            return _error('；'.join(errors))
        try:
            with transaction.atomic(using=_db_alias()):
                row.save()
                rel_errors = _replace_relations(row, table, payload)
                if rel_errors:
                    raise _ValidationAbort('；'.join(rel_errors))
        except _ValidationAbort as exc:
            return _error(str(exc))
        except IntegrityError:
            return _error(_conflict_message(spec, row), 409)
        _emit_basedata(cid, 'created')
        return Response(_serialize_many([row], table)[0], status=201)


class _ValidationAbort(Exception):
    """事务内校验失败中止（回滚后返回 400）。"""


def _conflict_message(spec, row):
    name = getattr(row, 'name', None)
    return f'名称已存在（{name}）' if name else '记录冲突'


class BasedataRowView(APIView):
    """GET 详情（含 relations）；PATCH 编辑（可带 relations 整体替换）；DELETE 删除。"""

    permission_classes = [IsAuthenticated]

    def _row(self, table, pk):
        model, spec = _model_for(table)
        if model is None:
            return None, None, _error('未知数据表', 404, table)
        row = model.objects.filter(pk=pk).first()
        if row is None:
            return None, None, _error('记录不存在', 404)
        return row, spec, None

    def get(self, request, cid, table, pk):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        row, spec, denied = self._row(table, pk)
        if denied:
            return denied
        return Response(_serialize_many([row], table)[0])

    def patch(self, request, cid, table, pk):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        row, spec, denied = self._row(table, pk)
        if denied:
            return denied
        payload = request.data if isinstance(request.data, dict) else {}
        errors = _apply_payload(row, spec, payload, creating=False)
        if errors:
            return _error('；'.join(errors))
        try:
            with transaction.atomic(using=_db_alias()):
                row.save()
                rel_errors = _replace_relations(row, table, payload)
                if rel_errors:
                    raise _ValidationAbort('；'.join(rel_errors))
        except _ValidationAbort as exc:
            return _error(str(exc))
        except IntegrityError:
            return _error(_conflict_message(spec, row), 409)
        _emit_basedata(cid, 'updated')
        return Response(_serialize_many([row], table)[0])

    def delete(self, request, cid, table, pk):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        row, spec, denied = self._row(table, pk)
        if denied:
            return denied
        from django.db.models import ProtectedError
        try:
            with transaction.atomic(using=_db_alias()):
                row.delete()
        except ProtectedError:
            return _error('该记录被其他数据引用，无法删除', 409)
        _emit_basedata(cid, 'deleted')
        return Response({'ok': True})


class BasedataImpactView(APIView):
    """GET .../{id}/impact —— 删除影响检查：{removable, refs}。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, table, pk):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        model, spec = _model_for(table)
        if model is None:
            return _error('未知数据表', 404, table)
        if not model.objects.filter(pk=pk).exists():
            return _error('记录不存在', 404)
        refs, removable = [], True
        for kind, label, count, hard in IMPACTS[table](pk):
            if count <= 0:
                continue
            refs.append({'kind': kind, 'label': label, 'count': count})
            if hard:
                removable = False
        return Response({'removable': removable, 'refs': refs})


class MapSettingsView(APIView):
    """GET .../basedata/map-settings —— 坐标模式/地理范围/图层元信息。

    面几何（省份平面图等）不在本接口返回：QGIS 工程可能有几 MB，按图层走
    ``map-layer?name=`` 懒加载，避免地图页首屏传输数 MB。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        from . import map_payload
        return Response(map_payload.map_meta(cid))


class MapLayerGeometryView(APIView):
    """GET .../basedata/map-layer?name=<图层名> —— 单个面图层的几何（按需加载）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _error('仅比赛成员可操作', 403)
        name = (request.query_params.get('name') or '').strip()
        if not name:
            return _error('缺少图层名', 400)
        from . import map_payload
        payload = map_payload.layer_geometry(cid, name)
        if payload is None:
            return _error('图层不存在', 404, name)
        return Response(payload)


class MapImportView(APIView):
    """POST .../basedata/map-import —— 导入 QGIS 工程（点→节点、线→边、面→区域）。

    请求：multipart `file`，接受 `.zip`（QGIS 工程 + 同目录 Shapefile 打包）或 `.qgz`；
    `replace=true` 时先清空现有地图节点/边再导入（幂等：同名节点复用、重复边跳过）。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _error('没有权限执行此操作', 403)
        import zipfile
        from pathlib import Path

        from apps.competition.basedata.map_import import GeoJSONError
        from apps.competition.basedata.map_import_qgis import import_qgis_project

        upload = request.FILES.get('file')
        replace = str(request.data.get('replace', '') or '').lower() in ('1', 'true', 'yes', 'on')
        if upload is None:
            return _error('请上传 QGIS 地图压缩包（.zip）或 .qgz 工程文件', 400)

        name = (upload.name or '').lower()
        if not name.endswith(('.qgz', '.zip')):
            return _error('只支持 .zip / .qgz 文件', 400)
        if upload.size > settings.PACKAGE_MAX_BYTES:
            return _error(
                f'地图文件过大，上限 {settings.PACKAGE_MAX_BYTES // 1024 // 1024}MB', 400)

        try:
            if name.endswith('.qgz'):
                with temporary_dir('qgis_project_') as tmp:
                    target = Path(tmp) / 'project.qgz'
                    with target.open('wb') as handle:
                        for chunk in upload.chunks():
                            handle.write(chunk)
                    report = import_qgis_project(target, replace=replace)
            else:
                # ZIP：解压后优先找 .qgz，其次 .qgs（工程与 Shapefile 一起打包的常见形式）
                with temporary_dir('qgis_zip_') as tmp:
                    target = Path(tmp) / 'project.zip'
                    with target.open('wb') as handle:
                        for chunk in upload.chunks():
                            handle.write(chunk)
                    with zipfile.ZipFile(target) as archive:
                        members = archive.infolist()
                        if len(members) > settings.PACKAGE_MAX_FILES:
                            return _error(
                                f'压缩包文件过多（> {settings.PACKAGE_MAX_FILES}）', 400)
                        total = sum(max(0, member.file_size) for member in members)
                        if total > settings.PACKAGE_MAX_UNCOMPRESSED_BYTES:
                            return _error(
                                '压缩包解压后体积过大，上限 '
                                f'{settings.PACKAGE_MAX_UNCOMPRESSED_BYTES // 1024 // 1024}MB',
                                400)
                        archive.extractall(tmp)
                    projects = list(Path(tmp).rglob('*.qgz'))
                    if projects:
                        report = import_qgis_project(projects[0], replace=replace)
                    else:
                        qgs_files = list(Path(tmp).rglob('*.qgs'))
                        if not qgs_files:
                            return _error('压缩包中没有 .qgz / .qgs 工程文件', 400)
                        report = import_qgis_project(qgs_files[0], replace=replace)
        except (GeoJSONError, zipfile.BadZipFile) as exc:
            return _error(str(exc), 400)
        _emit_basedata(cid, 'updated')
        return Response(report, status=201)
