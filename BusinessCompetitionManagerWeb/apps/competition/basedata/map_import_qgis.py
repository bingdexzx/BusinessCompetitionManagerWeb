"""QGIS 工程（.qgz）多图层导入（纯 Python，无需 QGIS）。

.qgz 是 ZIP，内含 .qgs 工程 XML 与 Shapefile 数据源（pyshp 读取）：点 → 节点（类型=图层名），
线 → 边（路径类型=图层名，保留完整折线），面 → 区域面/装饰图层（MapSettings.layers），
名称以「省」结尾的面图层 → Region 并把点归入省份。
"""
from __future__ import annotations

import shutil
import uuid

from defusedxml import ElementTree as ET
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.files.base import File
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from apps.common import context as ctx
from apps.common.tempdirs import make_temp_dir

from .map_import import (
    GeoJSONError, _Importer, has_ore_field, is_mine_type, ore_name, point_in_ring,
)
from .models import MapEdge, MapNode, MapSettings

POLYGON_COLORS = [
    '#F2A65A', '#7FB3D5', '#82C09A', '#E08B8B', '#B8A1D9',
    '#E6C56B', '#93C6C0', '#D8A7B1', '#A9C47F', '#C9B79C',
]
_NAME_PRIORITY = (
    # 名称字段优先：之前把 city_name/省份 放在 name 前面，矿点会被命名成城市/省份
    'name', 'Name', 'NAME', '名称',
    'mine_name', 'mine', '矿点', '矿点名称', '矿山', '矿山名称', '矿名', '矿床名称', 'ore_name',
    'city_name', '城市名', '市名', '省份名', '省份',
    '机场', '火车站', '码头', '高速站口', '高速站', '种类', '水路', '铁路干线', '航空线',
)
_MAX_POLYGON_FEATURES = 4000

# 浏览器可直接显示的背景图格式；GeoTIFF 需另行导出为图片
_RASTER_IMAGE_EXTS = {
    '.png': '.png', '.jpg': '.jpg', '.jpeg': '.jpg',
    '.webp': '.webp', '.gif': '.gif',
}

# 点图层的省份属性：DBF 字段名常为大写、中文也可能是「省份名/所在省」，多种写法都认；
# 读不到就退回按面图层几何归属。
_PROVINCE_FIELDS = (
    'province', 'prov', 'province_name', 'provincename', 'prov_name', 'city_province',
    'provinceid', 'prov_id', '省份', '省', '省份名', '省名', '所在省', '所在省份',
    '所属地区', '所在地区', '归属地区', '地区',
)

_CITY_FIELDS = (
    'city', 'city_name', 'cityname', 'city_id', 'cityid',
    '归属城市', '所属城市', '归属城市节点', '所属城市节点', '城市节点',
    '城市', '城市名', '所在城市', '归属地',
)


def _norm_key(name) -> str:
    return str(name or '').strip().lower().replace(' ', '').replace('_', '').replace('-', '')


_PROVINCE_KEYS = {_norm_key(item) for item in _PROVINCE_FIELDS}
_CITY_KEYS = {_norm_key(item) for item in _CITY_FIELDS}


def _province_of(props: dict) -> str:
    for key, value in (props or {}).items():
        if _norm_key(key) in _PROVINCE_KEYS:
            text = _text(value)
            if text:
                return text
    return ''


def _city_of(props: dict) -> str:
    for key, value in (props or {}).items():
        if _norm_key(key) in _CITY_KEYS:
            text = _text(value)
            if text:
                return text
    return ''


def _text(value) -> str:
    return '' if value is None else str(value).strip()


def _find_project_qgs(root: Path) -> Path:
    projects = sorted(root.rglob('*.qgs'))
    if not projects:
        raise GeoJSONError('压缩包/工程中没有 .qgs 文件')
    return projects[0]


def _local(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _read_extent(node) -> list[float] | None:
    """读取 QGIS maplayer/extent 的 [minX, minY, maxX, maxY]（与工程图层同坐标系）。"""
    for child in list(node):
        if _local(child.tag) not in ('extent', 'wgs84extent'):
            continue
        values = {_local(item.tag): (item.text or '').strip() for item in list(child)}
        try:
            bounds = [float(values['xmin']), float(values['ymin']),
                      float(values['xmax']), float(values['ymax'])]
        except (KeyError, ValueError):
            continue
        if bounds[0] < bounds[2] and bounds[1] < bounds[3]:
            return bounds
    return None


def _read_layers(qgs_path: Path) -> tuple[list[dict], list[dict]]:
    if qgs_path.stat().st_size > 64 * 1024 * 1024:
        raise GeoJSONError('QGIS 工程文件超过 64MB，拒绝解析')
    try:
        tree = ET.parse(qgs_path)
    except ET.ParseError as exc:
        raise GeoJSONError(f'QGIS 工程 XML 解析失败：{exc}') from exc
    root = tree.getroot()
    visible_by_id: dict[str, bool] = {}
    for node in root.iter():
        if _local(node.tag) != 'layer-tree-layer':
            continue
        layer_id = node.attrib.get('id') or ''
        checked = node.attrib.get('checked')
        visible_by_id[layer_id] = checked not in ('Qt::Unchecked', 'false', '0')

    layers: list[dict] = []
    rasters: list[dict] = []
    for node in root.iter():
        if _local(node.tag) != 'maplayer':
            continue
        layer_id = node.attrib.get('id') or ''
        values = {_local(child.tag): child.text or '' for child in list(node)}
        source = (values.get('datasource') or '').strip().strip('"')
        layer_type = node.attrib.get('type') or ''
        name = (values.get('layername') or values.get('name')
                or Path(source.split('|', 1)[0]).stem).strip()
        if layer_type == 'raster' or values.get('provider') in ('gdal', 'wms', 'xyz'):
            rasters.append({
                'id': layer_id,
                'name': name,
                'source': source,
                'provider': values.get('provider') or '',
                'visible': visible_by_id.get(layer_id, True),
                'bounds': _read_extent(node),
            })
            continue
        if not source.lower().endswith('.shp'):
            continue
        layers.append({
            'id': layer_id,
            'name': name,
            'source': source,
            'visible': visible_by_id.get(layer_id, True),
        })
    if not layers:
        raise GeoJSONError('工程中未找到 Shapefile 矢量图层（暂不支持 GeoPackage）')
    return layers, rasters


def _resolve_source(source: str, project_dir: Path, original_dir: Path | None = None) -> Path:
    raw = source.replace('\\', '/')
    candidate = Path(raw)
    candidates = [candidate] if candidate.is_absolute() else [
        project_dir / raw,
        (original_dir / raw) if original_dir else None,
    ]
    bases = [project_dir] + ([original_dir] if original_dir else [])
    resolved_bases = [base.resolve() for base in bases]

    def _within_bases(path: Path) -> bool:
        try:
            resolved = path.resolve()
        except OSError:
            return False
        return any(resolved.is_relative_to(base) for base in resolved_bases)

    for item in candidates:
        if item is not None and item.exists() and _within_bases(item):
            return item.resolve()
    # 工程内数据源可能是相对路径（如 ../../Documents/xxx.shp），优先按文件名在工程目录/上传目录查找。
    file_name = Path(raw).name
    for base in (project_dir, original_dir):
        if base is None:
            continue
        direct = base / file_name
        if direct.exists() and _within_bases(direct):
            return direct.resolve()
        matches = list(base.rglob(file_name))
        matches = [match for match in matches if _within_bases(match)]
        if matches:
            return matches[0].resolve()
    raise GeoJSONError(f'找不到图层数据源：{source}')


def _shapefile_features(path: Path):
    try:
        import shapefile
    except ImportError as exc:
        raise GeoJSONError('服务器缺少 pyshp 依赖，无法读取 Shapefile') from exc
    try:
        reader = shapefile.Reader(str(path), encoding='utf-8', encodingErrors='replace')
    except Exception as exc:
        raise GeoJSONError(f'Shapefile 读取失败：{path.name}：{exc}') from exc
    fields = [field[0] for field in reader.fields[1:]]
    try:
        for index, shape in enumerate(reader.shapes()):
            record = reader.record(index)
            props = {}
            for position, field in enumerate(fields):
                try:
                    props[field] = record[position]
                except (IndexError, KeyError):
                    props[field] = None
            yield shape, props
    finally:
        reader.close()


def _shape_kind(shape) -> str:
    shape_type = int(getattr(shape, 'shapeType', 0) or 0)
    if shape_type in (1, 11, 21):
        return 'POINT'
    if shape_type in (8, 18, 28):
        return 'MULTIPOINT'
    if shape_type in (3, 13, 23):
        return 'LINE'
    if shape_type in (5, 15, 25):
        return 'POLYGON'
    return 'UNKNOWN'


def _parts(shape) -> list[list[tuple[float, float]]]:
    points = [(float(x), float(y)) for x, y in (shape.points or [])]
    parts = list(shape.parts or [0])
    if not points:
        return []
    out = []
    for idx, start in enumerate(parts):
        end = parts[idx + 1] if idx + 1 < len(parts) else len(points)
        out.append(points[start:end])
    return out


def _feature_name(props: dict, fields: list[str], layer: str, index: int) -> str:
    # 矿点图层的名字必须是矿种：原料名取矿点节点名，取成地名会生成一堆假原料
    if is_mine_type(layer):
        ore = ore_name(props)
        if ore:
            return ore
    for key in _NAME_PRIORITY:
        value = _text((props or {}).get(key))
        if value:
            return value
    for key in fields:
        if key == 'id':
            continue
        value = _text((props or {}).get(key))
        if value:
            return value
    return f'{layer}-{index + 1}'


def _is_province_layer(name: str) -> bool:
    return name.endswith('省')


def _snap_edges_to_points(bounds: list[float]) -> None:
    """把线路端点节点吸附到最近的城市/机场/码头/车站/高速口，连通路网。

    QGIS 线图层的端点与点位图层常有 0.5~3 个地图单位的偏差；不吸附时
    每条线都是独立小组件，导航会显示“无路径”。

    性能：批量读入内存判定 + bulk_update/bulk_delete，避免逐边 EXISTS / 逐行 UPDATE。
    """
    import math
    from collections import defaultdict

    from .models import MapEdge, MapNode

    min_lon, min_lat, max_lon, max_lat = bounds
    span = max(max_lon - min_lon, max_lat - min_lat)
    if -180 <= min_lon <= 180 and -90 <= min_lat <= 90 and span <= 360:
        tolerance = 0.005  # 经纬度地图约 500m
    else:
        tolerance = max(3.0, span * 0.004)

    point_types = ('城市点位', '机场', '码头', '火车站', '高速口', '行政区域划分')
    point_nodes = list(
        MapNode.objects.filter(node_type__name__in=point_types)
        .select_related('node_type')
    )
    if not point_nodes:
        return

    def nearest_point(x: float, y: float):
        best = None
        best_distance = tolerance
        for point in point_nodes:
            distance = math.hypot(point.x - x, point.y - y)
            if distance <= best_distance:
                best = point
                best_distance = distance
        return best

    edges = list(MapEdge.objects.select_related('from_node', 'to_node'))
    pairs: dict[tuple[int, int], set[int]] = defaultdict(set)
    for edge in edges:
        pairs[(edge.from_node_id, edge.to_node_id)].add(edge.pk)

    touched = set()
    to_update = []
    to_delete = set()
    changed_at = timezone.now()
    for edge in edges:
        from_node = edge.from_node
        to_node = edge.to_node
        new_from = from_node
        new_to = to_node
        if from_node.node_type.name == '默认节点':
            snapped = nearest_point(from_node.x, from_node.y)
            if snapped is not None:
                new_from = snapped
                touched.add(from_node.id)
        if to_node.node_type.name == '默认节点':
            snapped = nearest_point(to_node.x, to_node.y)
            if snapped is not None:
                new_to = snapped
                touched.add(to_node.id)
        if new_from.id == new_to.id:
            to_delete.add(edge.pk)
            continue
        if new_from.id == from_node.id and new_to.id == to_node.id:
            continue

        def _others(a_id, b_id):
            return pairs.get((a_id, b_id), set()) - to_delete - {edge.pk}

        duplicate = bool(_others(new_from.id, new_to.id)
                         or _others(new_to.id, new_from.id))
        if duplicate:
            to_delete.add(edge.pk)
            continue
        path = edge.path or []
        if path and new_from.id != from_node.id:
            path[0] = [new_from.x, new_from.y]
        if path and new_to.id != to_node.id:
            path[-1] = [new_to.x, new_to.y]
        # 更新内存端点索引：后续边按更新后的端点判重（与逐条落库语义一致）
        pairs[(from_node.id, to_node.id)].discard(edge.pk)
        pairs[(new_from.id, new_to.id)].add(edge.pk)
        edge.from_node = new_from
        edge.to_node = new_to
        edge.path = path
        edge.updated_at = changed_at
        to_update.append(edge)

    if to_update:
        MapEdge.objects.bulk_update(
            to_update, ['from_node', 'to_node', 'path', 'updated_at'])
    if to_delete:
        MapEdge.objects.filter(pk__in=to_delete).delete()

    # 吸附后端点节点可能已没有边，清理掉，避免左/图例出现孤立点
    used_nodes = set()
    for (from_id, to_id), edge_ids in pairs.items():
        if edge_ids - to_delete:
            used_nodes.add(from_id)
            used_nodes.add(to_id)
    stale = [node_id for node_id in touched if node_id not in used_nodes]
    if stale:
        MapNode.objects.filter(pk__in=stale).delete()


def _resolve_raster_source(source: str, project_dir: Path, original_dir: Path | None):
    """背景图只允许来自上传包目录内，避免 QGIS 工程引用服务器任意文件。"""
    raw = str(source or '').strip().strip('"').replace('\\', '/')
    if raw.startswith('file://'):
        raw = raw[7:]
    path = _resolve_source(raw, project_dir, original_dir).resolve()
    allowed = []
    for base in (project_dir, original_dir):
        if base:
            allowed.append(Path(base).resolve())
    if not any(path.is_relative_to(base) for base in allowed):
        raise GeoJSONError('背景图层不在工程/上传目录内')
    return path


def _import_raster_background(rasters: list[dict], project_dir: Path,
                              original_dir: Path | None) -> dict:
    """把 QGIS 工程里的可见栅格背景存为比赛地图背景（仅浏览器可显示的图片）。"""
    if not rasters:
        return {'status': 'NONE'}
    competition_id = ctx.get_competition_id()
    if not competition_id:
        return {'status': 'SKIPPED', 'reason': '没有比赛上下文，无法保存背景图'}

    # QGIS 工程图层顺序是「上 → 下」；可见图层里取最下面一层作为背景
    visible = [item for item in rasters if item.get('visible')]
    hidden = [item for item in rasters if not item.get('visible')]
    ordered = list(reversed(visible)) + list(reversed(hidden))
    reason = '未找到可导入的背景图层'
    for raster in ordered:
        source = str(raster.get('source') or '')
        path_part = source.split('|', 1)[0].strip()
        suffix = Path(path_part).suffix.lower()
        if suffix not in _RASTER_IMAGE_EXTS:
            if suffix in ('.tif', '.tiff'):
                reason = '背景图层是 GeoTIFF，浏览器无法直接显示；请另存为 PNG/JPEG 后用「导入背景」上传'
            elif source.lower().startswith(('http://', 'https://')) or 'url=' in source.lower():
                reason = '背景图层是在线底图/XYZ，服务端不会下载；请用「导入背景」上传图片或填写图片地址'
            else:
                reason = f'背景图层不是可显示的图片：{path_part[:160] or raster.get("name") or "（空）"}'
            continue
        try:
            path = _resolve_raster_source(path_part, project_dir, original_dir)
        except GeoJSONError as exc:
            reason = str(exc)
            continue
        if path.stat().st_size > settings.UPLOAD_MAX_BYTES:
            reason = '背景图超过上传大小上限'
            continue

        from apps.global_.files.models import MapBackground

        extension = _RASTER_IMAGE_EXTS[suffix]
        with open(path, 'rb') as handle:
            relative = default_storage.save(
                f'map_backgrounds/{competition_id}/qgis-{uuid.uuid4().hex}{extension}',
                File(handle),
            )
        url = f'/api/files/view/{relative}'
        previous = MapBackground.objects.filter(competition_id=competition_id).first()
        MapBackground.objects.update_or_create(
            competition_id=competition_id,
            defaults={
                'file_path': relative,
                'url': url,
                'transform': None,
                'bounds': raster.get('bounds'),
            },
        )
        if previous and previous.file_path and previous.file_path != relative:
            try:
                default_storage.delete(previous.file_path)
            except Exception:
                pass
        return {
            'status': 'IMPORTED',
            'name': raster.get('name') or '',
            'file': relative,
            'url': url,
        }
    return {'status': 'SKIPPED', 'reason': reason}


def import_qgis_project(project_path: Path, *, replace: bool = False) -> dict:
    project_path = Path(project_path)
    temp_dir = make_temp_dir('qgis_import_')
    try:
        if project_path.suffix.lower() == '.qgz':
            try:
                with zipfile.ZipFile(project_path) as archive:
                    _check_archive_limits(archive)
                    archive.extractall(temp_dir)
            except zipfile.BadZipFile as exc:
                raise GeoJSONError('不是有效的 .qgz 工程文件') from exc
            qgs_path = _find_project_qgs(temp_dir)
        elif project_path.suffix.lower() == '.qgs':
            qgs_path = project_path
        else:
            raise GeoJSONError('只支持 .qgz / .qgs 工程')
        layers, rasters = _read_layers(qgs_path)
        resolved = []
        missing = []
        for layer in layers:
            try:
                layer['path'] = _resolve_source(
                    layer['source'], qgs_path.parent, project_path.parent)
                resolved.append(layer)
            except GeoJSONError:
                missing.append(layer['name'])
        if not resolved:
            raise GeoJSONError(
                '找不到图层数据源。请把 .qgz 和同目录的 .shp/.dbf/.shx/.prj 一起打成 ZIP 上传')
        report = _import_layers(resolved, replace=replace)
        try:
            report['background'] = _import_raster_background(
                rasters, qgs_path.parent, project_path.parent)
        except Exception as exc:  # 背景不是主流程：失败只报告，不阻断地图导入
            report['background'] = {
                'status': 'SKIPPED',
                'reason': f'背景图导入失败：{type(exc).__name__}: {exc}',
            }
        if missing:
            report['missingLayers'] = missing
        return report
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _check_archive_limits(archive: zipfile.ZipFile) -> None:
    """压缩包解压上限（与比赛包同一套上限）：防 zip bomb。"""
    members = archive.infolist()
    if len(members) > settings.PACKAGE_MAX_FILES:
        raise GeoJSONError(f'压缩包文件过多（> {settings.PACKAGE_MAX_FILES}）')
    total = sum(max(0, member.file_size) for member in members)
    if total > settings.PACKAGE_MAX_UNCOMPRESSED_BYTES:
        raise GeoJSONError(
            f'压缩包解压后体积过大，上限 {settings.PACKAGE_MAX_UNCOMPRESSED_BYTES // 1024 // 1024}MB')


def _import_layers(layers: list[dict], *, replace: bool) -> dict:
    """导入入口：整段包事务（失败整体回滚），避免上千条逐行写各自自动提交。"""
    alias = ctx.get_competition_alias() or 'default'
    with transaction.atomic(using=alias):
        return _import_layers_inner(layers, replace=replace)


def _import_layers_inner(layers: list[dict], *, replace: bool) -> dict:
    if replace:
        MapEdge.objects.all().delete()
        MapNode.objects.all().delete()

    importer = _Importer()
    layer_meta: list[dict] = []
    region_polygons: list[dict] = []
    region_layers: set[str] = set()
    all_points: list[tuple[float, float]] = []
    feature_layers: list[dict] = []

    # 先读取每个 Shapefile 的要素，按几何类型分类
    for item in layers:
        path = item['path']
        features = list(_shapefile_features(path))
        if not features:
            continue
        kind = _shape_kind(features[0][0])
        if not features:
            continue
        fields = list(features[0][1].keys())
        feature_layers.append({**item, 'features': features, 'kind': kind, 'fields': fields})

    # 矿点图层没有矿种列时节点名会退化成地名，原料名跟着错：导入报告里明确提示
    for item in feature_layers:
        if (item['kind'] in ('POINT', 'MULTIPOINT') and is_mine_type(item['name'])
                and not has_ore_field(item['fields'])):
            importer.report.setdefault('warnings', []).append(
                f'矿点图层「{item["name"]}」没有矿种字段（种类/矿种/矿物…），原料名可能取到地名')

    # 1) 面图层：省级图层建区域，其余作为面图层（可开关）
    for order, item in enumerate(feature_layers):
        if item['kind'] != 'POLYGON':
            continue
        is_province = _is_province_layer(item['name'])
        province_color = POLYGON_COLORS[order % len(POLYGON_COLORS)]
        features_out = []
        for index, (shape, props) in enumerate(item['features']):
            name = _feature_name(props, item['fields'], item['name'], index)
            for rings in _parts(shape):
                if len(rings) < 3:
                    continue
                all_points.extend(rings)
                region = item['name'] if is_province else ''
                feature = {
                    'name': '' if is_province else name,
                    'region': region,
                    'rings': [[[lon, lat] for lon, lat in rings]],
                    'color': province_color,
                }
                features_out.append(feature)
                if is_province:
                    region_polygons.append({'name': item['name'], 'rings': rings})
            if len(features_out) >= _MAX_POLYGON_FEATURES:
                break
        if is_province:
            region_layers.add(item['name'])
            layer_meta.append({
                'name': item['name'], 'kind': 'POLYGON', 'role': 'REGION',
                # 省份平面图只作区位参考，默认关闭；前端图例可手动勾开
                'color': province_color, 'visible': False, 'features': features_out,
            })
        else:
            layer_meta.append({
                'name': item['name'], 'kind': 'POLYGON',
                'role': 'DECORATION',
                'color': POLYGON_COLORS[order % len(POLYGON_COLORS)],
                # QGIS 里勾选的背景/装饰面图层应当显示；之前统一隐藏，
                # 导致带行政边界/底图面的工程导入后“没有背景”。
                'visible': bool(item.get('visible', True)),
                'features': features_out,
            })

    # 2) 点/线
    for _order, item in enumerate(feature_layers):
        if item['kind'] not in ('POINT', 'MULTIPOINT', 'LINE'):
            continue
        if item['kind'] in ('POINT', 'MULTIPOINT'):
            for index, (shape, props) in enumerate(item['features']):
                name = _feature_name(props, item['fields'], item['name'], index)
                region = _province_of(props)
                for part in _parts(shape):
                    for lon, lat in part:
                        all_points.append((lon, lat))
                        importer.node_at(
                            lon, lat, name=name, node_type=item['name'], region=region,
                            city=_city_of(props), unique_name=False, reuse_coord=False)
            node_type = importer.node_type(item['name'])
            layer_meta.append({
                'name': item['name'], 'kind': 'POINT', 'role': 'NODE',
                'color': node_type.color or '', 'visible': bool(item.get('visible', True)),
                'nodeTypeId': node_type.id, 'features': [],
            })
        else:
            for _index, (shape, props) in enumerate(item['features']):
                for path in _parts(shape):
                    if len(path) < 2:
                        continue
                    all_points.extend(path)
                    importer.edge(path[0], path[-1], {**props, 'pathType': item['name']}, path)
            path_type = importer.path_type(item['name'])
            layer_meta.append({
                'name': item['name'], 'kind': 'LINE', 'role': 'EDGE',
                'color': path_type.color or '', 'visible': bool(item.get('visible', True)),
                'pathTypeId': path_type.id, 'features': [],
            })

    # 3) 省份 Region + 点归属
    if region_layers:
        from apps.competition.regions.models import Region
        for name in sorted(region_layers):
            Region.objects.get_or_create(name=name)
        pending_nodes = []
        for node in MapNode.objects.filter(region=''):
            for polygon in region_polygons:
                if point_in_ring(node.x, node.y, polygon['rings']):
                    node.region = polygon['name']
                    pending_nodes.append(node)
                    break
        if pending_nodes:
            pending_at = timezone.now()
            for node in pending_nodes:
                node.updated_at = pending_at
            MapNode.objects.bulk_update(pending_nodes, ['region', 'updated_at'])

    if not all_points:
        raise GeoJSONError('工程图层中没有可识别的坐标')
    lons = [p[0] for p in all_points]
    lats = [p[1] for p in all_points]
    bounds = [min(lons), min(lats), max(lons), max(lats)]
    _snap_edges_to_points(bounds)

    settings = MapSettings.load()
    settings.mode = MapSettings.MODE_GEO
    settings.bounds = bounds
    settings.regions = region_polygons
    settings.layers = layer_meta
    settings.source = 'qgz'
    settings.imported_at = timezone.now()
    settings.save()

    # 线图层只是「互相压盖的折线」：端点相碰不共享节点、交叉处也没打断。
    # 统一做一次拓扑重建（端点吸附 + T 型接头 + 交点打断），导航才有真正的路网可用。
    from .map_rebuild import rebuild_topology
    topology = rebuild_topology(apply=True)
    # 矿点按「所属地区」归入原料（产地 + 空价），价格后续人工填；旧版按地名生成的假原料顺手清掉
    from .map_materials import sync_mine_materials
    materials = sync_mine_materials(apply=True, prune=True)

    importer.report['bounds'] = bounds
    importer.report['layers'] = len(layer_meta)
    importer.report['regionPolygons'] = len(region_polygons)
    importer.report['regions'] = len(region_layers)
    importer.report['topology'] = topology
    importer.report['materials'] = materials
    return importer.report
