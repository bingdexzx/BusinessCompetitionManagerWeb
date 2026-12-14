"""地图配置接口的读缓存：图层元信息与面图层几何分开返回。

QGIS 工程导入后 ``MapSettings.layers`` 常带几 MB 的面几何（省份平面图、区位图等），
一次全量返回会让地图页首屏卡几秒；这里：

- ``map_meta()``：模式/范围/图层名/类型/颜色/要素数量（KB 级），前端首屏只要这份；
- ``layer_geometry(name)``：单个面图层的 features，用户在图例里勾开时才拉，按图层缓存。

缓存键带 ``updated_at``，重新导入地图后自动失效（只读更新时间一列，不把 JSON 全读出来）。
"""
from __future__ import annotations

from apps.common.cache import remember

from .models import MapSettings

META_TIMEOUT = 600
GEOMETRY_TIMEOUT = 3600


def _stamp() -> str:
    """地图配置版本（updated_at），用于让缓存在重新导入后自动失效。"""
    value = MapSettings.objects.order_by('pk').values_list('updated_at', flat=True).first()
    return value.isoformat() if value else ''


def _layer_meta(layer: dict) -> dict:
    return {
        'name': layer.get('name') or '',
        'kind': layer.get('kind') or 'POLYGON',
        'role': layer.get('role') or 'DECORATION',
        'color': layer.get('color') or '',
        'visible': bool(layer.get('visible', True)),
        'nodeTypeId': layer.get('nodeTypeId'),
        'pathTypeId': layer.get('pathTypeId'),
        'featureCount': len(layer.get('features') or []),
        # 兼容旧版前端（未更新的 bundle 会读 layer.features.length，缺字段会渲染报错）：
        # 几何一律走 map-layer 接口，这里恒为空数组。
        'features': [],
    }


def _meta_payload() -> dict:
    settings = MapSettings.load()
    return {
        'mode': settings.mode,
        'bounds': settings.bounds or [],
        'source': settings.source,
        'importedAt': settings.imported_at.isoformat() if settings.imported_at else None,
        'layers': [_layer_meta(layer) for layer in (settings.layers or [])],
    }


def map_meta(cid) -> dict:
    """地图配置元信息（不含任何面几何）。"""
    return remember(
        'basedata-map', (cid, 'meta', _stamp()), _meta_payload, timeout=META_TIMEOUT)


def layer_geometry(cid, name: str) -> dict | None:
    """按图层名取面几何；图层不存在返回 None。"""
    stamp = _stamp()

    def build() -> dict:
        settings = MapSettings.load()
        for layer in settings.layers or []:
            if str(layer.get('name') or '') != name:
                continue
            return {
                'name': layer.get('name') or '',
                'kind': layer.get('kind') or 'POLYGON',
                'role': layer.get('role') or 'DECORATION',
                'color': layer.get('color') or '',
                'features': layer.get('features') or [],
            }
        return {}

    payload = remember(
        'basedata-map', (cid, 'layer', name, stamp), build, timeout=GEOMETRY_TIMEOUT)
    return payload or None
