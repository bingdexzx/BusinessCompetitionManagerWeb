"""区域 / 消费者需求 / 总览卡片视图（比赛域，路由挂 /api 前缀下）。

权限：读 = 本比赛成员；写 = can_manage_competition（对齐 basedata）。
区域在地图管理里创建（MapNode.region），总览页只做展示与卡片配置；
map-overview 的区域 = MapNode.region 去重 ∪ 已有 Region 实体，卡片值由服务端算好；
by-name 接口按区域名存卡片（无 Region 行时自动建）。
"""

from __future__ import annotations

import json
import re

from django.db.models import Count
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import can_manage_competition, can_read_competition
from apps.competition.regions import services as region_services
from apps.competition.regions.models import ConsumerDemand, Region
from apps.common.errors import api_error

# 公司「所在地」字段键：与地图节点名匹配，决定公司属于哪个区域
LOCATION_FIELD_KEY = 'location'


def _err(code: int, message: str) -> Response:
    return api_error(message, code)


_LOCATION_TOKEN_SEP = r'[,，、;；/|]'


def _rename_location_tokens(text: str, old: str, new: str) -> str:
    """按分隔符边界替换旧区域名（保留其余分隔符原样）。"""
    pattern = re.compile(
        r'(^|' + _LOCATION_TOKEN_SEP + r'+)(' + re.escape(old) + r')'
        r'(?=$|' + _LOCATION_TOKEN_SEP + r'+)')
    return pattern.sub(lambda m: f'{m.group(1)}{new}', text)


def _renamed_location_value(raw, old: str, new: str):
    """location 值整体改名，保持原存储形态（字符串 / JSON 字符串 / JSON 数组）。"""
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    stripped = text.strip()
    if stripped.startswith('['):
        try:
            items = json.loads(stripped)
            if isinstance(items, list):
                return json.dumps(
                    [new if str(item).strip() == old else item for item in items],
                    ensure_ascii=False)
        except (ValueError, TypeError):
            pass
    if stripped.startswith('"'):
        try:
            value = json.loads(stripped)
            if isinstance(value, str):
                return json.dumps(_rename_location_tokens(value, old, new),
                                  ensure_ascii=False)
        except (ValueError, TypeError):
            pass
    return _rename_location_tokens(text, old, new)


def _sync_region_rename(region: Region, old_name: str, cid) -> None:
    """改名同步按名称引用的数据：地图节点 region、公司「所在区域」字段值。

    这些引用都按名称匹配（MapNode.region / location 字段值），不同步会出现
    旧名/新名两个区域、公司归属丢失。location 变更写 FieldLog 留痕。
    """
    from apps.common.broadcast import emit_resource_changed_after_commit
    from apps.competition.basedata.models import MapNode
    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.industries.models import CompanyFieldValue

    old = (old_name or '').strip()
    if not old or old == region.name:
        return
    MapNode.objects.filter(region=old).update(region=region.name)
    for row in CompanyFieldValue.objects.filter(
            field_key=LOCATION_FIELD_KEY, fiscal_year__isnull=True).iterator():
        if old not in region_services._location_tokens(row.value):
            continue
        before = row.value
        row.value = _renamed_location_value(row.value, old, region.name)
        row.save(update_fields=['value', 'updated_at'])
        FieldLog.objects.create(
            company_id=row.company_id, field_key=LOCATION_FIELD_KEY,
            data_table='ENTITY', event=FieldLog.Event.VALUE_CHANGE, op='SET',
            before_raw=before, after_raw=row.value,
            source=FieldLog.Source.MANUAL,
        )
    emit_resource_changed_after_commit(cid, 'regions', 'updated', {'regionId': region.id})
    emit_resource_changed_after_commit(cid, 'companies', 'updated', {'reason': 'region-rename'})
    emit_resource_changed_after_commit(cid, 'basedata', 'updated', {'reason': 'region-rename'})


def _require_member(user, cid) -> bool:
    """读权限：本比赛成员（系统超级管理员恒通过）——实现在 apps.common.authority。"""
    return can_read_competition(user, cid)


def _region_data(region: Region, demand_count: int | None = None) -> dict:
    return {
        'id': region.id,
        'name': region.name,
        'description': region.description or '',
        'overviewCards': region.overview_cards or [],
        'demandCount': demand_count if demand_count is not None else None,
        'updatedAt': region.updated_at.isoformat(),
    }


def _demand_data(demand: ConsumerDemand) -> dict:
    return {
        'id': demand.id,
        'regionId': demand.region_id,
        'regionName': demand.region.name if demand.region_id else '',
        'productId': demand.product_id,
        'productName': demand.product_name or '',
        'quantity': demand.quantity,
        'note': demand.note or '',
        'updatedAt': demand.updated_at.isoformat(),
    }


def _resolve_cards_batch(cards_by_region: list[list]) -> list[list]:
    """批量补全卡片并算好当前值（公司/字段缺失 → valid=False）。

    取值优先最新财年行，其次无财年行，无行时用字段初始值。
    跨区域一次性预载公司/字段/字段值，避免每个区域各 3 条 SQL。
    """
    from apps.competition.companies.models import Company
    from apps.competition.industries.models import CompanyFieldValue, IndustryField

    cleaned_lists = [
        [c for c in (cards or []) if isinstance(c, dict)]
        for cards in cards_by_region
    ]
    company_ids = {
        c.get('companyId')
        for cards in cleaned_lists for c in cards if c.get('companyId')
    }
    field_ids = {
        c.get('industryFieldId')
        for cards in cleaned_lists for c in cards if c.get('industryFieldId')
    }
    company_exists = {c.id: True for c in Company.objects.filter(pk__in=company_ids)}
    fields = {f.id: f for f in IndustryField.objects.filter(pk__in=field_ids)}

    field_keys = {f.field_key for f in fields.values()}
    best = {}
    if company_ids and field_keys:
        for row in CompanyFieldValue.objects.filter(
                company_id__in=company_ids, field_key__in=field_keys).select_related('fiscal_year'):
            key = (row.company_id, row.field_key)
            current = best.get(key)
            if current is None:
                best[key] = row
                continue
            current_year = current.fiscal_year.year if current.fiscal_year_id else None
            row_year = row.fiscal_year.year if row.fiscal_year_id else None
            if row_year is not None and (current_year is None or row_year > current_year):
                best[key] = row

    resolved: list[list] = []
    for cards in cleaned_lists:
        out = []
        for card in cards:
            field = fields.get(card.get('industryFieldId'))
            valid = bool(card.get('companyId') in company_exists and field)
            value = None
            if valid:
                row = best.get((card.get('companyId'), field.field_key))
                value = row.value if row is not None else field.default_value
            out.append({
                'id': card.get('id'),
                'displayName': card.get('displayName'),
                'companyId': card.get('companyId'),
                'industryFieldId': card.get('industryFieldId'),
                'zone': card.get('zone') or 'bottom',
                'value': value,
                'valid': valid,
                'fieldType': field.field_type if field else '',
            })
        resolved.append(out)
    return resolved


def _batched_local_companies(region, companies_by_region: dict, company_by_id: dict,
                             matched_ids: list) -> list:
    """区域内公司（内存聚合版）：Company.region FK ∪ location 匹配（含多值），按 id 去重。"""
    out, seen = [], set()

    def _add(company):
        if company is None or company['id'] in seen:
            return
        seen.add(company['id'])
        out.append(dict(company))

    if region is not None:
        for company in companies_by_region.get(region.id, ()):
            _add(company)
    for company_id in matched_ids:
        _add(company_by_id.get(company_id))
    return out


def _province_polygon_names() -> set[str]:
    """地图配置里的省级面名称（QGIS 导入的「省」图层）；空集 = 该地图没有省份面数据。

    只读 MapSettings.region_names 轻量列（导入时派生的区域名列表），
    不加载 regions 里的面几何 JSONB。
    """
    try:
        from apps.competition.basedata.models import MapSettings

        names = (MapSettings.objects.filter(pk=1)
                 .values_list('region_names', flat=True).first())
        if names is None:
            MapSettings.load()  # 首次访问建默认行（空区域列表）
            names = []
    except Exception:  # noqa: BLE001 —— 地图配置缺失时退回旧行为
        return set()
    return {str(name).strip() for name in (names or [])
            if isinstance(name, str) and name.strip()}


def _map_overview() -> list:
    """区域概览聚合：地图节点区域（首次出现顺序）∪ 已有 Region 实体。

    有省份面数据时，地图节点自动收集的区域只保留省份（避免矿点等节点的城市文本被当成
    区域）；显式建过的 Region 实体（区域管理里新建）仍全部展示。

    性能：所有区域共用一次预载（节点 / 公司 / location 字段值 / 卡片资源），
    按区域只做内存聚合，不再每区重复扫表。
    """
    from apps.competition.basedata.models import MapNode
    from apps.competition.companies.models import Company
    from apps.competition.industries.models import CompanyFieldValue, IndustryField

    province_names = _province_polygon_names()

    # 1) 节点一次读出：既决定区域顺序，也收集各区域节点名集合（location 匹配用）
    names, seen = [], set()
    node_names_by_region: dict[str, set[str]] = {}
    for _node_id, region_name, node_name in (
            MapNode.objects.order_by('id').values_list('id', 'region', 'name')):
        if not region_name:
            continue
        if region_name not in seen and (not province_names or region_name in province_names):
            seen.add(region_name)
            names.append(region_name)
        if node_name:
            node_names_by_region.setdefault(region_name, set()).add(node_name)

    region_by_name = {}
    for region in Region.objects.all().order_by('id'):
        region_by_name[region.name] = region
        if region.name not in seen:
            seen.add(region.name)
            names.append(region.name)

    # 2) 公司一次读出（按 region FK 分组 + 按 id 索引）
    companies_by_region: dict[int, list] = {}
    company_by_id: dict[int, dict] = {}
    for cid_, cname, industry_key, region_id in (
            Company.objects.order_by('id')
            .values_list('id', 'name', 'industry_key', 'region_id')):
        item = {'id': cid_, 'name': cname, 'industryKey': industry_key}
        company_by_id[cid_] = item
        if region_id is not None:
            companies_by_region.setdefault(region_id, []).append(item)

    # 3) location 字段值一次读出，内存里按区域节点名匹配
    matched_by_region: dict[str, list[int]] = {}
    if node_names_by_region and IndustryField.objects.filter(
            field_key=LOCATION_FIELD_KEY).exists():
        location_rows = list(
            CompanyFieldValue.objects.filter(field_key=LOCATION_FIELD_KEY)
            .values_list('company_id', 'value'))
        for region_name, node_names in node_names_by_region.items():
            matched = {
                company_id for company_id, value in location_rows
                if company_id and (region_services._location_tokens(value) & node_names)
            }
            if matched:
                matched_by_region[region_name] = sorted(matched)

    # 4) 卡片资源跨区域一次预载
    cards_by_region = _resolve_cards_batch([
        region_by_name[name].overview_cards if name in region_by_name else []
        for name in names
    ])

    out = []
    for index, name in enumerate(names):
        region = region_by_name.get(name)
        out.append({
            'id': region.id if region else None,
            'region': name,
            'companies': _batched_local_companies(
                region, companies_by_region, company_by_id,
                matched_by_region.get(name, [])),
            'cards': cards_by_region[index],
        })
    return out


class RegionMapOverviewView(APIView):
    """GET /api/competitions/{cid}/regions/map-overview（区域总览页数据源）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        return Response(_map_overview())


class RegionCardsByNameView(APIView):
    """PUT /regions/by-name/<name>/overview-cards（按区域名存卡片）：区域由地图管理创建，无 Region 行时按名建。"""

    permission_classes = [IsAuthenticated]

    def put(self, request, cid, name):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        name = (name or '').strip()
        if not name:
            return _err(400, '缺少区域名称')
        cards = None
        if isinstance(request.data, dict):
            cards = request.data.get('cards')
        if cards is None and isinstance(request.data, list):
            cards = request.data
        if not isinstance(cards, list):
            return _err(400, 'cards 必须是数组')

        cleaned = []
        for index, card in enumerate(cards):
            if not isinstance(card, dict) or not str(card.get('displayName') or '').strip():
                return _err(400, '每张数据框必须包含 displayName')
            cleaned.append({
                'id': str(card.get('id') or f'c-{index + 1}'),
                'displayName': str(card.get('displayName')).strip(),
                'companyId': card.get('companyId'),
                'industryFieldId': card.get('industryFieldId'),
                'zone': card.get('zone') or 'bottom',
            })
        region, _created = Region.objects.get_or_create(name=name)
        region.overview_cards = cleaned
        region.save(update_fields=['overview_cards', 'updated_at'])
        return Response({'success': True})


def _resolve_product_name(product_id) -> str:
    if not product_id:
        return ''
    from apps.competition.basedata.models import DataModelRecord

    record = (DataModelRecord.objects.filter(
        type__key='products', pk=product_id).only('name').first())
    return record.name if record else ''


class RegionListView(APIView):
    """GET /api/competitions/{cid}/regions（含需求数）；POST 新建区域。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        counts = {
            row['region_id']: row['n']
            for row in ConsumerDemand.objects.values('region_id').annotate(n=Count('id'))
        }
        qs = Region.objects.all()
        keyword = (request.query_params.get('q') or '').strip()
        if keyword:
            qs = qs.filter(name__icontains=keyword)
        return Response([_region_data(r, counts.get(r.id, 0)) for r in qs])

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        name = (request.data.get('name') or '').strip()
        if not name:
            return _err(400, '区域名称不能为空')
        if Region.objects.filter(name=name).exists():
            return _err(400, '区域名称已存在')
        region = Region.objects.create(
            name=name,
            description=request.data.get('description') or '',
        )
        return Response(_region_data(region, 0), status=status.HTTP_201_CREATED)


def _validate_region_value(field, value) -> str:
    """手工改区域字段值按 field_type 校验（与公司字段同思路）：非法值会让公式静默跳过。"""
    import math

    ft = (field.field_type or '').upper()
    if ft == 'NUMBER':
        try:
            number = float(value)
        except (TypeError, ValueError):
            return f'「{field.name}」的值必须是数值'
        if not math.isfinite(number):
            return f'「{field.name}」的值必须是有限数值'
        return ''
    if ft == 'BOOL':
        if isinstance(value, bool):
            return ''
        if str(value).strip().lower() in ('true', 'false', '1', '0'):
            return ''
        return f'「{field.name}」只接受 true / false'
    if ft == 'DATE':
        from datetime import date as _date

        text = value if isinstance(value, str) else str(value)
        try:
            _date.fromisoformat(text)
        except (TypeError, ValueError):
            return f'「{field.name}」的值必须是日期（YYYY-MM-DD）'
        return ''
    return ''


class RegionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        region = Region.objects.filter(pk=pk).first()
        if region is None:
            return _err(404, '区域不存在')
        return Response(_region_data(region))

    def patch(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        region = Region.objects.filter(pk=pk).first()
        if region is None:
            return _err(404, '区域不存在')
        old_name = region.name
        if 'name' in request.data:
            name = (request.data.get('name') or '').strip()
            if not name:
                return _err(400, '区域名称不能为空')
            if Region.objects.filter(name=name).exclude(pk=pk).exists():
                return _err(400, '区域名称已存在')
            region.name = name
        if 'description' in request.data:
            region.description = request.data.get('description') or ''
        if region.name != old_name:
            _sync_region_rename(region, old_name, cid)
        region.save()
        return Response(_region_data(region))

    def delete(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        region = Region.objects.filter(pk=pk).first()
        if region is None:
            return _err(404, '区域不存在')
        # 名下仍有地图节点时禁止删除（否则总览仍会从节点列出该区域，卡片配置却已丢失）
        from apps.competition.basedata.models import MapNode

        if MapNode.objects.filter(region=region.name).exists():
            return _err(400, '该区域下仍有地图节点，无法删除')
        # 删除后 ConsumerDemand 随 CASCADE 删除、Company.region 走 SET_NULL（无悬空 region_id）。
        region.delete()
        return Response({'ok': True})


class RegionOverviewCardsView(APIView):
    """GET/PUT/PATCH /regions/{pk}/overview-cards（整表替换）。

    卡片按 industryFieldId 取值；PUT 时缺 industryFieldKey 会用 industryFieldId 补齐。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        region = Region.objects.filter(pk=pk).first()
        if region is None:
            return _err(404, '区域不存在')
        return Response(region.overview_cards or [])

    def put(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        region = Region.objects.filter(pk=pk).first()
        if region is None:
            return _err(404, '区域不存在')
        cards = request.data if isinstance(request.data, list) else request.data.get('cards')
        if not isinstance(cards, list):
            return _err(400, '卡片配置必须是数组')
        normalized = []
        for card in cards:
            if not isinstance(card, dict) or not card.get('displayName'):
                return _err(400, '每张卡片必须包含 displayName')
            if 'industryFieldKey' not in card and 'industryFieldId' in card:
                card = {**card, 'industryFieldKey': card['industryFieldId']}
            normalized.append(card)
        region.overview_cards = normalized
        region.save(update_fields=['overview_cards', 'updated_at'])
        return Response(normalized)

    patch = put


def _parse_quantity(raw):
    """数量解析：接受 int 与数字字符串（含 ``'30.0'``）；非法/非整数返回 None。"""
    if raw in (None, ''):
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        pass
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return int(value) if value.is_integer() else None


def _resolve_demand_region(data):
    """定位需求所属区域：regionId 优先，否则按区域名取/建（区域在地图管理里创建，总览页只拿得到名字）。"""
    region_id = data.get('regionId')
    if region_id not in (None, ''):
        region = Region.objects.filter(pk=region_id).first()
        return region, (None if region is not None else _err(400, '区域不存在'))
    name = (data.get('region') or '').strip() if isinstance(data.get('region'), str) else ''
    if name:
        region, _created = Region.objects.get_or_create(name=name)
        return region, None
    return None, _err(400, '缺少区域（regionId 或 region 区域名）')


class ConsumerDemandListView(APIView):
    """GET/POST /consumer-demands（?regionId 过滤）；POST 支持 {region: 区域名}（总览页口径）或 {regionId}。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        qs = ConsumerDemand.objects.select_related('region').all()
        region_id = request.query_params.get('regionId')
        if region_id and str(region_id).isdigit():
            qs = qs.filter(region_id=int(region_id))
        return Response([_demand_data(d) for d in qs])

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        region, error = _resolve_demand_region(request.data)
        if error is not None:
            return error
        quantity = _parse_quantity(request.data.get('quantity'))
        if quantity is None:
            return _err(400, '数量必须是整数')
        demand = ConsumerDemand.objects.create(
            region=region,
            product_id=request.data.get('productId') or None,
            product_name=(request.data.get('productName') or '').strip()
            or _resolve_product_name(request.data.get('productId')),
            quantity=quantity,
            note=request.data.get('note') or '',
        )
        region_services.recompute_region_demands(region.id)
        return Response(_demand_data(demand), status=status.HTTP_201_CREATED)


class ConsumerDemandDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        demand = ConsumerDemand.objects.filter(pk=pk).first()
        if demand is None:
            return _err(404, '消费者需求不存在')
        return Response(_demand_data(demand))

    def patch(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        demand = ConsumerDemand.objects.filter(pk=pk).first()
        if demand is None:
            return _err(404, '消费者需求不存在')
        old_region_id = demand.region_id
        if 'regionId' in request.data or 'region' in request.data:
            region, error = _resolve_demand_region(request.data)
            if error is not None:
                return error
            demand.region = region
        if 'productId' in request.data:
            demand.product_id = request.data.get('productId') or None
            demand.product_name = _resolve_product_name(demand.product_id)
        if 'productName' in request.data:
            demand.product_name = (request.data.get('productName') or '').strip()
        if 'quantity' in request.data:
            quantity = _parse_quantity(request.data.get('quantity'))
            if quantity is None:
                return _err(400, '数量必须是整数')
            demand.quantity = quantity
        if 'note' in request.data:
            demand.note = request.data.get('note') or ''
        demand.save()
        region_services.recompute_region_demands(old_region_id)
        if demand.region_id != old_region_id:
            region_services.recompute_region_demands(demand.region_id)
        return Response(_demand_data(demand))

    def delete(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        demand = ConsumerDemand.objects.filter(pk=pk).first()
        if demand is None:
            return _err(404, '消费者需求不存在')
        region_id = demand.region_id
        demand.delete()
        region_services.recompute_region_demands(region_id)
        return Response({'ok': True})


# ---------------------------------------------------------------- 区域字段
# 定义由比赛包提供（比赛级，所有区域共用一套）；值按区域存。

def _region_field_data(field, value=None) -> dict:
    return {
        'id': field.id,
        'key': field.field_key,
        'name': field.name,
        'fieldType': field.field_type,
        'defaultValue': field.default_value,
        'formula': field.formula or '',
        'visible': bool(field.visible),
        'timerEnabled': field.timer_enabled,
        'timerTrigger': field.timer_trigger,
        'timerOp': field.timer_op,
        'timerValue': field.timer_value,
        'timerValueField': field.timer_value_field,
        'value': value,
        'updatedAt': field.updated_at.isoformat(),
    }


class RegionFieldDefinitionListView(APIView):
    """GET /competitions/{cid}/region-fields：本比赛区域字段定义（比赛包导入）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        from apps.competition.regions.models import RegionField
        rows = RegionField.objects.all().order_by('id')
        return Response([_region_field_data(f) for f in rows])


class RegionFieldValuesByNameView(APIView):
    """GET /competitions/{cid}/regions/by-name/<name>/field-values：某区域展示中的区域字段值。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, name):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        from apps.competition.regions.models import RegionField

        region = Region.objects.filter(name=name).first()
        values = (
            region_services.region_values_map(region.id)
            if region is not None else {}
        )
        # 区域总览只展示 visible=True 的字段；隐藏字段仍参与公式与合同效果
        rows = RegionField.objects.filter(visible=True).order_by('id')
        return Response([
            _region_field_data(f, values.get(f.field_key, f.default_value))
            for f in rows
        ])


class RegionFieldValuesBatchView(APIView):
    """GET /competitions/{cid}/regions/field-values?names=<JSON 字符串数组>。

    区域总览按区域逐个拉值会随区域数产生 N 个请求；批量接口一次返回「区域名 → 可见字段值列表」，
    语义与单个 by-name 接口一致（未匹配区域返回默认值；隐藏字段不返回；进行中财年值覆盖历史行）。
    """

    permission_classes = [IsAuthenticated]
    MAX_NAMES = 200

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return _err(403, '仅比赛成员可操作')
        import json

        try:
            names = json.loads(request.query_params.get('names') or '[]')
        except ValueError:
            return _err(400, 'names 必须是 JSON 字符串数组')
        if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
            return _err(400, 'names 必须是 JSON 字符串数组')
        clean_names = []
        for item in names:
            name = item.strip()
            if name and name not in clean_names:
                clean_names.append(name)
        if len(clean_names) > self.MAX_NAMES:
            return _err(400, f'names 最多 {self.MAX_NAMES} 个')

        from apps.competition.regions.models import RegionField, RegionFieldValue

        fields = list(RegionField.objects.filter(visible=True).order_by('id'))
        region_ids = dict(Region.objects.filter(name__in=clean_names).values_list('name', 'id'))
        values_by_region: dict = {}
        if region_ids:
            from apps.competition.regions import services as region_services

            rid_list = list(region_ids.values())
            target = region_services.current_region_fiscal_year()
            if target is not None:
                for rid, key, value in (
                    RegionFieldValue.objects
                    .filter(region_id__in=rid_list, fiscal_year=target)
                    .values_list('region_id', 'field_key', 'value')
                ):
                    values_by_region.setdefault(rid, {})[key] = value
            for rid, key, value in (
                RegionFieldValue.objects
                .filter(region_id__in=rid_list, fiscal_year__isnull=True)
                .values_list('region_id', 'field_key', 'value')
            ):
                values_by_region.setdefault(rid, {}).setdefault(key, value)

        result = {}
        for name in clean_names:
            rid = region_ids.get(name)
            values = values_by_region.get(rid, {}) if rid is not None else {}
            result[name] = [
                _region_field_data(field, values.get(field.field_key, field.default_value))
                for field in fields
            ]
        return Response({'values': result})


class RegionFieldValueByNameView(APIView):
    """PATCH /competitions/{cid}/regions/by-name/<name>/field-values/<key>：超级管理员手工改值。"""

    permission_classes = [IsAuthenticated]

    def patch(self, request, cid, name, key):
        if not can_manage_competition(request.user, cid):
            return _err(403, '无权管理本比赛基础数据')
        from apps.competition.fieldlogs.models import FieldLog
        from apps.competition.fiscal.models import FiscalYear
        from apps.competition.regions.models import RegionField

        field = RegionField.objects.filter(field_key=key).first()
        if field is None:
            return _err(404, '区域字段未定义（应由比赛包提供）')
        if (field.formula or '').strip():
            return _err(400, f'区域字段「{field.name}」由公式计算，不能手工改值')

        value = request.data.get('value')
        if value is None or (isinstance(value, str) and not value.strip()):
            return _err(400, '字段值必填')
        type_error = _validate_region_value(field, value)
        if type_error:
            return _err(400, type_error)

        target_year = region_services.current_region_fiscal_year()
        fiscal_year_id = request.data.get('fiscalYearId')
        if fiscal_year_id not in (None, ''):
            try:
                target_year = FiscalYear.objects.get(pk=int(fiscal_year_id))
            except (TypeError, ValueError, OverflowError, FiscalYear.DoesNotExist):
                return _err(400, '指定财年不存在')
        from django.db import transaction

        from apps.common import context as ctx
        from apps.competition.fieldlogs.models import FieldChange
        from apps.competition.fieldlogs.services import record_field_change

        with transaction.atomic(using=ctx.get_competition_alias() or 'default'):
            from apps.competition.contracts.freeze import assert_region_writable, ContractError
            region, _created = Region.objects.get_or_create(name=name)
            region_services.lock_region_row(region.pk)
            try:
                assert_region_writable(region.pk, key)
            except ContractError as exc:
                return api_error(str(exc), 409)
            target_year, _locked_row = region_services.lock_region_value(
                region.id, key, field.default_value, fiscal_year=target_year)
            before = region_services.read_region_value(
                region.id, key, field.default_value, fiscal_year=target_year)
            row = region_services.write_region_value(
                region.id, key, value, fiscal_year=target_year)
            FieldLog.objects.create(
                company=None, region=region, field_key=key, data_table='REGION',
                event=FieldLog.Event.VALUE_CHANGE, op='SET',
                before_raw=before, after_raw=value, source=FieldLog.Source.MANUAL,
                fiscal_year=target_year,
                operator_id=request.user.id, operator_username=request.user.username,
            )
            record_field_change(
                target=FieldChange.Target.REGION,
                region=region, field_key=key, fiscal_year=target_year,
                op='SET', value=value, before=before, after=value,
                source=FieldLog.Source.MANUAL, role=FieldChange.Role.OTHER,
                operator=request.user,
            )
        return Response({'key': key, 'value': row.value, 'version': row.version})
