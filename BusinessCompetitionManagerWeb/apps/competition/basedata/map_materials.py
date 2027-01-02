"""把地图上的矿点按节点自带的「所属地区」属性归入原料。

规则：
- 原料名直接取矿点节点名（导入时矿点名 = 矿种，见 ``map_import.is_mine_type``）；
  所属地区取节点导入的 ``region``（QGIS「所属地区」等字段）；
- 不再按坐标就近匹配城市，也不要求地区必须是「城市点位」节点；
- 同一矿种只建一条原料（动态类型 materials 中 name 唯一），产地收集所有所属地区；
- 矿点名和**城市/区域**同名时视为「没取到矿种」：旧版把地名当矿种，这种矿点不计入原料；
- 地区名能对上**非矿点**节点时，按节点匹配城市开采费，无报价时建空价（0）；
- 幂等：已有原料补缺地区与空价；旧版就近生成的 0 价产地会清掉，
  人工填过非零价格的产地保留，绝不覆盖人工价格；
- ``prune=True`` 时清掉旧版「矿点名 = 地名」留下的假原料：没人填过价、
  产地只有自己、价格只挂在矿点/已删节点上——这些一定是自动生成的垃圾行。
"""
from __future__ import annotations

import json
import math

from django.db import transaction

from apps.common.context import get_competition_alias

from . import dataschema as svc
from .models import DataModelRecord, DataModelRelation, DataModelType, MapNode

MINE_NODE_TYPE = '矿点'
PLACE_NODE_TYPES = ('城市点位', '行政区域划分')
PRICE_NODE_TYPES = ('行政区域划分', '城市点位')


def _load_origin(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return [part.strip() for part in str(value).split(',') if part.strip()]
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return [part.strip() for part in str(value).split(',') if part.strip()]


def _load_prices(value) -> dict[str, float]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): parsed[key] for key in parsed}


def _origin_key(value) -> str:
    """地区名归一：去空白、去尾部「市」，用于地区值与地图节点名匹配。"""
    text = str(value or '').replace('\u3000', ' ').strip()
    text = ''.join(text.split())
    if text.endswith('市') and len(text) > 1:
        text = text[:-1]
    return text


def _price_nonzero(value) -> bool:
    try:
        return float(value or 0) != 0
    except (TypeError, ValueError):
        return False


def _price_node(candidates: list[MapNode]):
    """地区同名节点里挑价格挂靠节点：行政区域划分 → 城市点位 → 其他节点。"""
    for type_name in PRICE_NODE_TYPES:
        for node in candidates:
            if node.node_type.name == type_name:
                return node
    return candidates[0] if candidates else None


def plan_mine_materials() -> dict:
    """算出「矿种 → 所属地区」的规划（不写库，不做就近兜底）。"""
    nodes = list(MapNode.objects.select_related('node_type').all())
    mines = [node for node in nodes if node.node_type.name == MINE_NODE_TYPE]
    # 价格只挂在地理节点（城市/区域）上：矿点节点不能给自己挂价
    place_nodes = [node for node in nodes if node.node_type.name != MINE_NODE_TYPE]
    place_keys = {_origin_key(node.name) for node in place_nodes
                  if node.node_type.name in PLACE_NODE_TYPES}
    nodes_by_name: dict[str, list[MapNode]] = {}
    for node in place_nodes:
        nodes_by_name.setdefault(_origin_key(node.name), []).append(node)

    plan: dict[str, dict] = {}
    unmatched: list[str] = []
    skipped: list[str] = []
    for mine in mines:
        origin = str(mine.region or '').strip()
        if not origin:
            unmatched.append(mine.name)
            continue
        if _origin_key(mine.name) in place_keys:
            # 矿点名等于城市/区域名：旧版把地名当矿种了，不能再拿它建原料
            skipped.append(mine.name)
            continue
        entry = plan.setdefault(
            mine.name, {'origins': set(), 'priceNodes': {}, 'mines': 0})
        entry['origins'].add(origin)
        price_node = _price_node(nodes_by_name.get(_origin_key(origin), []))
        if price_node is not None:
            entry['priceNodes'][price_node.id] = price_node.name
        entry['mines'] += 1

    return {'plan': plan, 'mines': len(mines),
            'unmatched': unmatched, 'skipped': sorted(set(skipped)),
            'node_ids_by_name': {node.name: node.id for node in place_nodes},
            'node_ids': {str(node.id) for node in nodes}}


def _site_quotes():
    """按原料记录和城市名匹配开采报价，节点 ID 仅在当前地图中有效。"""
    links = DataModelRelation.objects.filter(
        relation_type__key='sites.materials', from_object__kind='record',
        to_object__kind='record').values_list('from_object__ref_id', 'to_object__ref_id', 'attrs')
    cities = dict(DataModelRecord.objects.filter(type__key='sites').values_list('pk', 'name'))
    quotes = {}
    for site, material, attrs in links:
        if site not in cities:
            continue
        try:
            cost = float((attrs or {}).get('cost'))
        except (ValueError, TypeError, OverflowError):
            continue
        if math.isfinite(cost) and cost > 0:
            by_city = quotes.setdefault(material, {})
            city = _origin_key(cities[site])
            if city in by_city and by_city[city] != cost:
                by_city[city] = None
            else:
                by_city[city] = cost
    return quotes


def _material_field(material, key: str, default=None):
    return (material.data or {}).get(key, default)


def _auto_origins(material) -> list[str] | None:
    """自动生成的产地是 JSON 数组；人工录入是纯文本 → 返回 None。"""
    raw = str(_material_field(material, 'origin', '') or '').strip()
    if not raw.startswith('['):
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, list):
        return None
    return [str(item) for item in parsed]


def plan_stale_materials(keep_names: set[str]) -> list[DataModelRecord]:
    """旧版「矿点名 = 地名」留下的假原料：产地只有自己、没填过价、价格只挂在矿点/已删节点上。"""
    if not keep_names:
        return []
    node_types = {str(node.id): node.node_type.name
                  for node in MapNode.objects.select_related('node_type')}
    stale = []
    type_obj = DataModelType.objects.filter(key='materials').first()
    if type_obj is None:
        return []
    for material in DataModelRecord.objects.filter(
            type=type_obj).exclude(name__in=keep_names):
        if _auto_origins(material) != [material.name]:
            continue
        prices = _load_prices(_material_field(material, 'node_prices', ''))
        if not prices or any(_price_nonzero(value) for value in prices.values()):
            continue
        if any(node_types.get(key) not in (None, MINE_NODE_TYPE) for key in prices):
            continue
        stale.append(material)
    return stale


def sync_mine_materials(*, apply: bool = False, prune: bool = False, quotes_only: bool = False) -> dict:
    """按规划创建/补齐原料；apply=False 只算不写；prune=True 顺手清掉旧版地名假原料。"""
    type_obj = DataModelType.objects.filter(key='materials').first()
    if type_obj is None:
        # 新比赛库由 provisioning 预置类型；测试库或被手动清理过的比赛库在这里兜底。
        from .dataschema_seed import seed_default_schema

        seed_default_schema(publish=True)
        type_obj = DataModelType.objects.filter(key='materials').first()
    if type_obj is None:
        raise svc.DataSchemaError('原料动态类型 materials 尚未初始化，不能同步地图矿点')
    computed = plan_mine_materials()
    plan = computed['plan']
    quotes = _site_quotes() if plan else {}
    filled = 0
    existing = {
        material.name: material
        for material in DataModelRecord.objects.filter(type=type_obj)
    }
    stale = plan_stale_materials(set(plan)) if prune else []

    to_create: list[dict] = []
    to_update: list[tuple[DataModelRecord, dict]] = []
    unchanged = 0
    details = []

    for ore in sorted(plan):
        entry = plan[ore]
        price_ids = sorted(entry['priceNodes'])
        origin_names = sorted(entry['origins'])
        material = existing.get(ore)
        if quotes_only and (not material or material.pk not in quotes):
            continue
        details.append({
            'name': ore,
            'mines': entry['mines'],
            'origins': origin_names,
            'exists': material is not None,
        })
        if material is None:
            to_create.append({
                'name': ore,
                'origin': json.dumps(origin_names, ensure_ascii=False),
                'node_prices': json.dumps({str(node_id): 0 for node_id in price_ids}),
                'carbon_emission_coefficient': 0.0,
            })
            continue

        origins = _load_origin(_material_field(material, 'origin', ''))
        before_origins = set(origins)
        # 旧版把整串「甲、乙」当作一个地点，拆开后再由地图校验。
        origins = [part.strip() for origin in origins for part in origin.split('、') if part.strip()]
        prices = _load_prices(_material_field(material, 'node_prices', ''))
        before_prices = dict(prices)
        # 地图重导后节点 id 会变：清掉指向已不存在节点的价格，避免脏数据越积越多
        alive = computed['node_ids']
        alive_prices = {key: value for key, value in prices.items() if key in alive}
        planned_ids = {str(node_id) for node_id in price_ids}
        prices = {
            key: value for key, value in alive_prices.items()
            if key in planned_ids or _price_nonzero(value)
        }
        changed = prices != before_prices
        # 旧逻辑按就近城市生成的产地/空价要清掉；人工填过非零价格的旧产地保留。
        planned_names = set(origin_names)
        node_ids_by_name = computed['node_ids_by_name']
        kept_origins = []
        for name in dict.fromkeys(origins):
            legacy_id = node_ids_by_name.get(name)
            legacy_price = prices.get(str(legacy_id), 0) if legacy_id is not None else 0
            legacy_priced = _price_nonzero(legacy_price)
            if name in planned_names or legacy_priced or (legacy_id is None and material.pk not in quotes):
                kept_origins.append(name)
        origins = kept_origins
        for name in origin_names:
            if name not in origins:
                origins.append(name)
                changed = True
        for node_id in price_ids:
            key = str(node_id)
            city = _origin_key(entry['priceNodes'][node_id])
            quote = quotes.get(material.pk, {}).get(city)
            if quote and not _price_nonzero(prices.get(key)):
                prices[key] = quote
                filled += 1
            prices.setdefault(key, 0)
        if set(origins) != before_origins or prices != before_prices:
            changed = True
        if not changed:
            unchanged += 1
            continue
        to_update.append((
            material,
            {
                'origin': json.dumps(sorted(origins), ensure_ascii=False),
                'node_prices': json.dumps(
                    {key: prices[key] for key in sorted(prices)}, ensure_ascii=False),
            },
        ))

    report = {
        'applied': False,
        'pricesFilled': filled,
        'mines': computed['mines'],
        'origins': len({origin for entry in plan.values() for origin in entry['origins']}),
        'materials': len(plan),
        'created': len(to_create),
        'updated': len(to_update),
        'unchanged': unchanged,
        'pruned': [material.name for material in stale],
        'unmatched': computed['unmatched'],
        'skipped': computed['skipped'],
        'details': details,
        'changed': bool(to_create or to_update or stale),
    }
    if not apply or not report['changed']:
        return report

    alias = get_competition_alias() or 'default'
    with transaction.atomic(using=alias):
        for item in to_create:
            svc.create_record(
                type_obj,
                {
                    'name': item['name'],
                    'data': {
                        'origin': item['origin'],
                        'node_prices': item['node_prices'],
                        'carbon_emission_coefficient': item['carbon_emission_coefficient'],
                    },
                },
            )
        for material, changed_data in to_update:
            svc.update_record(material, {'data': changed_data})
        if stale:
            for material in stale:
                svc.delete_record(material)
    report['applied'] = True
    return report
