"""商社 API：GET/POST /api/firms、GET/PATCH/DELETE /api/firms/<pk>。

商社是组织主数据：读公开（注册页/个人档案选商社），写仅系统超级管理员。
删除商社不删账号：``User.firm`` 为 ``SET_NULL``，仅把账号的商社置空。
"""

from django.conf import settings
from django.core.cache import cache
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsSystemSuperAdmin
from apps.global_.firms.models import Firm
from apps.common.errors import api_error

NAME_MAX_LENGTH = 120


def _error(message: str, code: int = 400) -> Response:
    return api_error(message, code)


def _firm_data(firm: Firm) -> dict:
    return {'id': firm.id, 'name': firm.name, 'region': firm.region}


def _clean_name(raw):
    """清洗商社名称；返回 (name, 错误响应)。"""
    name = (raw or '').strip() if isinstance(raw, str) else ''
    if not name:
        return None, _error('商社名称必填')
    if len(name) > NAME_MAX_LENGTH:
        return None, _error(f'商社名称最长 {NAME_MAX_LENGTH} 个字符')
    return name, None


class FirmListCreateView(APIView):
    """GET /api/firms?q= 列表搜索；POST /api/firms 新建（系统超级管理员）。"""

    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [IsSystemSuperAdmin()]

    def get(self, request):
        keyword = (request.query_params.get('q') or '').strip()
        cache_key = 'firms:all:v1'
        if not keyword and not settings.TESTING:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)
        qs = Firm.objects.all()
        if keyword:
            qs = qs.filter(name__icontains=keyword)
        data = [_firm_data(f) for f in qs[:200]]
        if not keyword and not settings.TESTING:
            cache.set(cache_key, data, 30)
        return Response(data)

    def post(self, request):
        name, error = _clean_name(request.data.get('name'))
        if error is not None:
            return error
        if Firm.objects.filter(name=name).exists():
            return _error('商社名称已存在')
        firm = Firm.objects.create(
            name=name, region=(request.data.get('region') or '').strip())
        cache.delete('firms:all:v1')
        return Response(_firm_data(firm), status=201)


class FirmDetailView(APIView):
    """GET /api/firms/<pk>；PATCH 改名/地区、DELETE 删除（写操作仅系统超级管理员）。"""

    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [IsSystemSuperAdmin()]

    def get(self, request, pk):
        firm = Firm.objects.filter(pk=pk).first()
        if firm is None:
            return _error('商社不存在', 404)
        return Response(_firm_data(firm))

    def patch(self, request, pk):
        firm = Firm.objects.filter(pk=pk).first()
        if firm is None:
            return _error('商社不存在', 404)
        if 'name' in request.data:
            name, error = _clean_name(request.data.get('name'))
            if error is not None:
                return error
            if Firm.objects.filter(name=name).exclude(pk=pk).exists():
                return _error('商社名称已存在')
            firm.name = name
        if 'region' in request.data:
            firm.region = (request.data.get('region') or '').strip()
        firm.save()
        cache.delete('firms:all:v1')
        return Response(_firm_data(firm))

    def delete(self, request, pk):
        firm = Firm.objects.filter(pk=pk).first()
        if firm is None:
            return _error('商社不存在', 404)
        firm.delete()  # User.firm 走 SET_NULL：账号保留，仅清空商社
        cache.delete('firms:all:v1')
        return Response({'ok': True})
