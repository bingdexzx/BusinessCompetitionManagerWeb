"""仅供 tests_lifecycle 的临时 ASGI 服务使用，生产路由不加载。"""

from django.urls import include, path, re_path
from django.views.static import serve

from apps.common.testing import repo_root

DIST = repo_root() / 'BusinessCompetitionManagerWebFrontend' / 'dist'

urlpatterns = [
    path('', include('BusinessCompetitionManagerWeb.urls')),
    path('assets/<path:path>', serve, {'document_root': DIST / 'assets'}),
    re_path(r'^(?:login|competitions(?:/.*)?)?$', serve,
            {'path': 'index.html', 'document_root': DIST}),
]
