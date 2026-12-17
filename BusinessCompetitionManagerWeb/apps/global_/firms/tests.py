"""商社 API 测试：读公开、写仅系统超级管理员；新建/改名唯一性；删除不清账号。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.global_.firms.models import Firm

User = get_user_model()


class FirmApiTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.admin = User.objects.create_user(
            username='sadmin', password='x' * 12, email='sadmin@test.local', is_superuser=True)
        self.player = User.objects.create_user(
            username='splayer', password='x' * 12, email='splayer@test.local')
        self.client = APIClient()

    def _as(self, user):
        self.client.force_authenticate(user)

    # ------------------------------------------------------------ 读

    def test_list_is_public(self):
        Firm.objects.create(name='公开商社', region='华东')
        resp = self.client.get('/api/firms')  # 未登录（注册页要用）
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([s['name'] for s in resp.json()], ['公开商社'])

    def test_search_filters_by_name(self):
        Firm.objects.create(name='第一商社')
        Firm.objects.create(name='第二商社')
        resp = self.client.get('/api/firms', {'q': '第一'})
        self.assertEqual([s['name'] for s in resp.json()], ['第一商社'])

    # ------------------------------------------------------------ 写权限

    def test_create_requires_superuser(self):
        self._as(self.player)
        resp = self.client.post('/api/firms', {'name': '无权商社'}, format='json')
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Firm.objects.filter(name='无权商社').exists())

    def test_update_and_delete_require_superuser(self):
        firm = Firm.objects.create(name='受保护商社')
        self._as(self.player)
        self.assertEqual(
            self.client.patch(f'/api/firms/{firm.id}', {'name': '改名'}, format='json').status_code,
            403)
        self.assertEqual(self.client.delete(f'/api/firms/{firm.id}').status_code, 403)
        self.assertTrue(Firm.objects.filter(pk=firm.id).exists())

    # ------------------------------------------------------------ 增删改

    def test_create_firm(self):
        self._as(self.admin)
        resp = self.client.post('/api/firms', {'name': '新建商社', 'region': '华北'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        body = resp.json()
        self.assertEqual(body['name'], '新建商社')
        self.assertEqual(body['region'], '华北')
        self.assertTrue(Firm.objects.filter(pk=body['id']).exists())

    def test_create_rejects_blank_and_duplicate(self):
        self._as(self.admin)
        self.assertEqual(
            self.client.post('/api/firms', {'name': '  '}, format='json').status_code, 400)
        Firm.objects.create(name='已存在商社')
        resp = self.client.post('/api/firms', {'name': '已存在商社'}, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('已存在', resp.json()['message'])
        self.assertEqual(Firm.objects.filter(name='已存在商社').count(), 1)

    def test_patch_renames_and_rejects_duplicate(self):
        firm = Firm.objects.create(name='原名商社')
        Firm.objects.create(name='占用商社')
        self._as(self.admin)

        resp = self.client.patch(
            f'/api/firms/{firm.id}', {'name': '新名商社', 'region': '华南'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        firm.refresh_from_db()
        self.assertEqual(firm.name, '新名商社')
        self.assertEqual(firm.region, '华南')

        resp = self.client.patch(f'/api/firms/{firm.id}', {'name': '占用商社'}, format='json')
        self.assertEqual(resp.status_code, 400)
        firm.refresh_from_db()
        self.assertEqual(firm.name, '新名商社')

    def test_patch_same_name_is_allowed(self):
        """名称未变时不应被判重复（排除自身）。"""
        firm = Firm.objects.create(name='稳定商社')
        self._as(self.admin)
        resp = self.client.patch(
            f'/api/firms/{firm.id}', {'name': '稳定商社', 'region': '西南'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.content)
        firm.refresh_from_db()
        self.assertEqual(firm.region, '西南')

    def test_delete_keeps_users_and_clears_firm(self):
        firm = Firm.objects.create(name='待删商社')
        member = User.objects.create_user(
            username='smember', password='x' * 12, email='smember@test.local', firm=firm)
        self._as(self.admin)
        resp = self.client.delete(f'/api/firms/{firm.id}')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(Firm.objects.filter(pk=firm.id).exists())
        member.refresh_from_db()
        self.assertIsNone(member.firm_id)  # 账号保留，商社置空（SET_NULL）

    def test_missing_firm_404(self):
        self._as(self.admin)
        self.assertEqual(self.client.get('/api/firms/999999').status_code, 404)
        self.assertEqual(
            self.client.patch('/api/firms/999999', {'name': 'x'}, format='json').status_code, 404)
        self.assertEqual(self.client.delete('/api/firms/999999').status_code, 404)
