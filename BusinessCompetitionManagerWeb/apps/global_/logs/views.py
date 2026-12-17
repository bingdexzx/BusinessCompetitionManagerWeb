"""日志中心 API：网络日志查询、设备列表与导出。

权限：查看网络日志 / 设备管理 / 导出日志仅**系统超级管理员**。
只增不删：日志无修改/删除接口；导出动作本身也入网络日志。
"""

import hashlib
import json

from django.core.cache import cache
from django.db.models import Q
from django.db.models.fields.json import KeyTextTransform
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.devices import localize_snapshot
from apps.common.permissions import IsSystemSuperAdmin
from apps.global_.logs.models import Device, NetworkLog


class NetworkLogListView(APIView):
    permission_classes = [IsSystemSuperAdmin]

    def get(self, request):
        qs = NetworkLog.objects.select_related('user').all()
        params = request.query_params
        try:
            if params.get('userId'):
                qs = qs.filter(user_id=params['userId'])
            if params.get('competitionId'):
                qs = qs.filter(competition_id=params['competitionId'])
            if params.get('deviceId'):
                qs = qs.filter(device_id=params['deviceId'])
            if params.get('traceId'):
                qs = qs.filter(trace_id=params['traceId'])
            if params.get('status'):
                qs = qs.filter(status=int(params['status']))
            if params.get('method'):
                qs = qs.filter(method=params['method'].upper())
            if params.get('path'):
                qs = qs.filter(path__icontains=params['path'])
            if params.get('from'):
                qs = qs.filter(occurred_at__gte=params['from'])
            if params.get('to'):
                qs = qs.filter(occurred_at__lte=params['to'])
        except (ValueError, TypeError, OverflowError):
            return Response(
                {'code': 400, 'message': '查询参数无效', 'details': ''},
                status=400)

        # 设备快照 UA 过滤：hasUa=1 只看带 UA 的请求（浏览器真实访问）；
        # excludeUa=xxx 排除 UA 含该子串的请求（例如压测客户端 BCM-LoadTest）。
        has_ua = str(params.get('hasUa') or '').strip().lower() in ('1', 'true', 'yes')
        exclude_ua = (params.get('excludeUa') or '').strip()
        if has_ua or exclude_ua:
            qs = qs.annotate(_device_ua=KeyTextTransform('ua', 'device_snapshot'))
        if has_ua:
            qs = qs.filter(_device_ua__isnull=False).exclude(_device_ua='')
        if exclude_ua:
            qs = qs.filter(Q(_device_ua__isnull=True) | ~Q(_device_ua__icontains=exclude_ua))

        try:
            limit = min(int(params.get('limit', 50) or 50), 200)
            offset = max(0, int(params.get('offset', 0) or 0))
        except (TypeError, ValueError):
            return Response(
                {'code': 400, 'message': 'limit/offset 必须是整数', 'details': ''},
                status=400)
        # COUNT(*) 在按月分区表上较贵：同一组筛选条件 10 秒内复用总数。
        filter_key = {
            key: params.get(key) for key in (
                'userId', 'competitionId', 'deviceId', 'traceId', 'status',
                'method', 'path', 'from', 'to', 'hasUa', 'excludeUa',
            ) if params.get(key)
        }
        cache_key = 'netlog:total:' + hashlib.sha256(
            json.dumps(filter_key, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        total = cache.get(cache_key)
        if total is None:
            total = qs.count()
            cache.set(cache_key, total, 10)
        rows = list(qs.order_by('-occurred_at', '-id')[offset:offset + limit])

        return Response({
            'items': [
                {
                    'id': r.id,
                    'traceId': r.trace_id,
                    'occurredAt': r.occurred_at.isoformat(),
                    'method': r.method,
                    'path': r.path,
                    'query': r.query,
                    'status': r.status,
                    'durationMs': r.duration_ms,
                    'ip': r.ip,
                    'userId': r.user_id,
                    'username': r.user.username if r.user else None,
                    'competitionId': r.competition_id,
                    'deviceSnapshot': localize_snapshot(r.device_snapshot),
                    'payloadDigest': r.payload_digest,
                    'responseDigest': r.response_digest,
                }
                for r in rows
            ],
            'total': total,
        })


class DeviceListView(APIView):
    """设备管理（仅系统超级管理员）。"""

    permission_classes = [IsSystemSuperAdmin]

    def get(self, request):
        qs = Device.objects.select_related('user').all()
        if request.query_params.get('userId'):
            qs = qs.filter(user_id=request.query_params['userId'])
        rows = qs.order_by('-last_login_at')[:200]
        return Response([
            {
                'id': d.id,
                'userId': d.user_id,
                'username': d.user.username,
                'os': d.os,
                'browser': d.browser,
                'screen': d.screen,
                'ip': d.ip,
                'ua': d.ua,
                'firstLoginAt': d.first_login_at.isoformat(),
                'lastLoginAt': d.last_login_at.isoformat(),
            }
            for d in rows
        ])


class NetworkLogExportView(APIView):
    """导出网络日志（仅系统超级管理员；导出动作本身也入日志），返回 JSON。"""

    permission_classes = [IsSystemSuperAdmin]

    def post(self, request):
        ids = request.data.get('ids') or []
        qs = NetworkLog.objects.select_related('user').all()
        if ids:
            qs = qs.filter(pk__in=ids[:1000])
        else:
            qs = qs.order_by('-occurred_at')[:1000]
        return Response({'items': [
            {
                'id': r.id, 'traceId': r.trace_id, 'occurredAt': r.occurred_at.isoformat(),
                'method': r.method, 'path': r.path, 'status': r.status,
                'durationMs': r.duration_ms, 'ip': r.ip,
                'username': r.user.username if r.user else None,
                'competitionId': r.competition_id,
                'deviceSnapshot': localize_snapshot(r.device_snapshot),
            }
            for r in qs
        ]})
