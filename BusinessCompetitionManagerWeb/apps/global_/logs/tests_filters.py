"""网络日志列表：设备 UA 过滤（hasUa / excludeUa）。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.global_.logs.models import NetworkLog


class NetworkLogUaFilterTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            username='ua_admin', password='x' * 12, email='ua@test.local')
        NetworkLog.objects.create(
            trace_id='browser', method='GET', path='/api/demo/browser', status=200,
            device_snapshot={'ua': 'Mozilla/5.0 (Windows NT 10.0) Chrome/122.0 Safari/537.36'})
        NetworkLog.objects.create(
            trace_id='loadtest', method='GET', path='/api/demo/loadtest', status=200,
            device_snapshot={'ua': 'BCM-LoadTest/2.0'})
        NetworkLog.objects.create(
            trace_id='empty', method='GET', path='/api/demo/empty', status=200,
            device_snapshot={})
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def _ids(self, query):
        response = self.client.get(f'/api/logs/network?path=/api/demo&{query}')
        self.assertEqual(response.status_code, 200)
        return {row['traceId'] for row in response.json()['items']}

    def test_has_ua_only_browser_rows(self):
        self.assertEqual(self._ids('hasUa=1'), {'browser', 'loadtest'})

    def test_exclude_ua_keeps_null_and_non_matching(self):
        self.assertEqual(self._ids('excludeUa=LoadTest'), {'browser', 'empty'})

    def test_has_ua_combined_with_exclude_ua(self):
        self.assertEqual(
            self._ids('hasUa=1&excludeUa=LoadTest'), {'browser'})
