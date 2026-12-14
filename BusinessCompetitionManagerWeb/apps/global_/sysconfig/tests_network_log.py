"""系统设置 — 网络日志开关：关闭后中间件不再写 NetworkLog。"""

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import include, path
from rest_framework.test import APIClient

from apps.global_.logs.models import NetworkLog
from apps.global_.sysconfig.models import SystemConfig
from apps.global_.sysconfig.service import (
    invalidate_network_log_cache,
    network_log_enabled,
    set_network_log_enabled,
)

User = get_user_model()

# 模拟根路由挂载（生产由根路由 include 引入）
urlpatterns = [
    path('api/', include('apps.global_.sysconfig.urls')),
]

URL = '/api/system/network-log'


@override_settings(ROOT_URLCONF=__name__, NETWORK_LOG_ASYNC=False)
class NetworkLogSettingTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            'netlog_admin', 'netlog_admin@example.com', 'adminpass123')
        self.member = User.objects.create_user(
            'netlog_member', 'netlog_member@example.com', 'memberpass123')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def tearDown(self):
        SystemConfig.objects.all().delete()
        NetworkLog.objects.all().delete()
        invalidate_network_log_cache()
        super().tearDown()

    # ---------------------------------------------------------------- API

    def test_default_enabled(self):
        """从未保存过开关：默认记录网络日志。"""
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {'networkLogEnabled': True})

    def test_put_toggles_and_persists(self):
        """PUT false 落库；GET 与生效值都跟着变；再打开也生效。"""
        resp = self.client.put(URL, {'networkLogEnabled': False}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {'networkLogEnabled': False})
        self.assertFalse(SystemConfig.load().network_log_enabled)
        self.assertFalse(network_log_enabled())
        self.assertEqual(self.client.get(URL).json(), {'networkLogEnabled': False})

        resp = self.client.put(URL, {'networkLogEnabled': True}, format='json')
        self.assertEqual(resp.json(), {'networkLogEnabled': True})
        self.assertTrue(SystemConfig.load().network_log_enabled)
        self.assertEqual(self.client.get(URL).json(), {'networkLogEnabled': True})

    def test_put_rejects_non_boolean(self):
        """只接受布尔值：1 / 'false' / null 一律 400。"""
        for index, value in enumerate((1, 'false', None)):
            with self.subTest(value=value):
                resp = self.client.put(URL, {'networkLogEnabled': value}, format='json')
                self.assertEqual(resp.status_code, 400)
                body = resp.json()
                self.assertEqual(body['code'], 400)
                self.assertIn('布尔', body['message'])
        self.assertFalse(SystemConfig.objects.exists())

    def test_non_superuser_forbidden(self):
        """非系统超级管理员：GET/PUT 都 403。"""
        client = APIClient()
        client.force_authenticate(self.member)
        for label, call in (
            ('GET', lambda: client.get(URL)),
            ('PUT', lambda: client.put(URL, {'networkLogEnabled': False}, format='json')),
        ):
            with self.subTest(label):
                resp = call()
                self.assertEqual(resp.status_code, 403)
                self.assertEqual(resp.json()['code'], 403)

    # ---------------------------------------------------------------- 中间件

    def test_enabled_writes_network_log(self):
        """开关打开（默认）：普通请求写一条网络日志。"""
        set_network_log_enabled(True)
        before = NetworkLog.objects.count()
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(NetworkLog.objects.count(), before + 1)

    def test_disabled_skips_network_log(self):
        """关闭后：请求不再写网络日志（历史日志保留）。"""
        set_network_log_enabled(False)
        before = NetworkLog.objects.count()
        for _ in range(3):
            self.assertEqual(self.client.get(URL).status_code, 200)
        self.assertEqual(NetworkLog.objects.count(), before)

    def test_reenabling_resumes_logging(self):
        """关闭后再打开：恢复写日志。"""
        set_network_log_enabled(False)
        self.client.get(URL)
        set_network_log_enabled(True)
        before = NetworkLog.objects.count()
        self.client.get(URL)
        self.assertEqual(NetworkLog.objects.count(), before + 1)
