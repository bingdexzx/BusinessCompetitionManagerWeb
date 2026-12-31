"""消息中心只读：管理员与参赛选手均不可发信。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient


class SendDisabledTests(TestCase):
    databases = {'default'}

    def setUp(self):
        self.member = get_user_model().objects.create_user(
            username='msg_member', password='x' * 12, email='member@test.local')
        self.admin = get_user_model().objects.create_superuser(
            username='msg_admin', password='x' * 12, email='admin@test.local')
        self.receiver = get_user_model().objects.create_user(
            username='msg_receiver', password='x' * 12, email='receiver@test.local')
        self.client = APIClient()

    def _send(self):
        return self.client.post('/api/messages/send', {
            'title': '测试消息',
            'body': '正文',
            'recipientUserIds': [self.receiver.id],
        }, format='json')

    def test_participant_cannot_send(self):
        self.client.force_authenticate(self.member)
        resp = self._send()
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn('关闭发送', resp.json()['message'])

    def test_superuser_cannot_send(self):
        self.client.force_authenticate(self.admin)
        resp = self._send()
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_anonymous_cannot_send(self):
        resp = self._send()
        self.assertIn(resp.status_code, (401, 403))

    def test_inbox_invalid_pagination_is_rejected(self):
        self.client.force_authenticate(self.member)
        for url in ('/api/messages?limit=abc', '/api/messages?offset=xyz'):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 400, resp.content)
        for url in ('/api/messages?limit=-1', '/api/messages?offset=-1'):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200, resp.content)

    def test_read_notifies_only_owner_after_commit(self):
        from unittest.mock import patch
        from .services import send_inmail
        from .models import MessageRecipient

        send_inmail(title='跨设备同步', recipient_ids=[self.receiver.pk])
        recipient = MessageRecipient.objects.get(user=self.receiver)
        self.client.force_authenticate(self.receiver)
        with patch('apps.global_.messages.services._push') as push:
            with self.captureOnCommitCallbacks(execute=True):
                result = self.client.post(f'/api/messages/{recipient.pk}/read')
                self.assertEqual(result.status_code, 200)
                push.assert_not_called()
            push.assert_called_once_with(self.receiver.pk, {'type': 'inbox:changed'})
