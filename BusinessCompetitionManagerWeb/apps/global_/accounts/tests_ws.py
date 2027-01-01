"""WebSocket 通知通道测试：鉴权、分组推送与资源变更断线重放。"""

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from rest_framework_simplejwt.tokens import RefreshToken

from BusinessCompetitionManagerWeb.asgi import application

User = get_user_model()


class NotificationConsumerTests(TransactionTestCase):
    """连接鉴权 + 分组推送（跨线程读库，故用 TransactionTestCase）。"""

    def _token_for(self, user) -> str:
        refresh = RefreshToken.for_user(user)
        refresh['tv'] = user.token_version
        return str(refresh.access_token)

    def test_reject_without_token(self):
        async def run():
            communicator = WebsocketCommunicator(application, '/ws/notifications')
            connected, _code = await communicator.connect()
            self.assertFalse(connected)
            await communicator.disconnect()

        async_to_sync(run)()

    def test_reject_stale_token_version(self):
        user = User.objects.create_user(username='ws_user2', password='x' * 12)
        token = self._token_for(user)
        user.bump_token_version()  # 顶号：旧 token 立即失效

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications?token={token}')
            connected, _code = await communicator.connect()
            self.assertFalse(connected)
            await communicator.disconnect()

        async_to_connect = run
        async_to_sync(async_to_connect)()

    def test_push_reaches_subscribed_user(self):
        user = User.objects.create_user(username='ws_user3', password='x' * 12)
        token = self._token_for(user)

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications?token={token}')
            connected, _code = await communicator.connect()
            self.assertTrue(connected)

            layer = get_channel_layer()
            await layer.group_send(
                f'user_{user.id}',
                {'type': 'user.notification',
                 'payload': {'type': 'notification', 'title': '测试提醒'}},
            )
            message = await communicator.receive_json_from(timeout=5)
            self.assertEqual(message.get('title'), '测试提醒')

            # 保活 ping
            await communicator.send_json_to({'type': 'ping'})
            pong = await communicator.receive_json_from(timeout=5)
            self.assertEqual(pong.get('type'), 'pong')
            await communicator.disconnect()

        async_to_sync(run)()

    def test_revoked_membership_stops_live_delivery(self):
        user = User.objects.create_user(username='ws_revoked', password='x' * 12, is_superuser=True)
        token = self._token_for(user)

        async def run():
            ws = WebsocketCommunicator(application, f'/ws/notifications?token={token}')
            self.assertTrue((await ws.connect())[0])
            await ws.send_json_to({'type': 'subscribe', 'competitionId': 42})
            self.assertEqual((await ws.receive_json_from(timeout=5))['type'], 'resource:subscribed')
            await User.objects.filter(pk=user.pk).aupdate(is_superuser=False)
            await get_channel_layer().group_send('comp_42', {
                'type': 'resource.changed', 'competitionId': 42, 'resource': 'contracts', 'seq': 1,
            })
            self.assertEqual((await ws.receive_json_from(timeout=5))['type'], 'resource:denied')
            await User.objects.filter(pk=user.pk).aupdate(is_active=False)
            await ws.send_json_to({'type': 'ping'})
            self.assertEqual((await ws.receive_output(timeout=5))['code'], 4401)
            await ws.disconnect()

        async_to_sync(run)()

    def test_broadcast_permission_batch_and_revocation(self):
        import asyncio
        from unittest.mock import patch

        from apps.global_.accounts import consumers
        from apps.global_.competitions.models import Competition
        from apps.global_.memberships.models import CompetitionMembership

        comp = Competition.objects.create(name='推送测试', code='PUSH', db_name='comp_push')
        member = User.objects.create_user(username='push_member', email='member@example.test')
        admin = User.objects.create_user(username='push_admin', email='admin@example.test', is_superuser=True)
        other = User.objects.create_user(username='push_other', email='other@example.test')
        membership = CompetitionMembership.objects.create(
            competition=comp, user=member, identity='PLAYER')
        ids = [member.pk, admin.pk, other.pk] * 100
        with self.assertNumQueries(1):
            users = consumers._load_push_access(comp.pk, ids)
        self.assertTrue(users[member.pk][1])
        self.assertTrue(users[admin.pk][1])
        self.assertFalse(users[other.pk][1])

        async def run():
            with patch.object(consumers, '_load_push_access',
                              wraps=consumers._load_push_access) as load:
                results = await asyncio.gather(*(consumers._push_access(comp.pk, uid) for uid in ids))
                self.assertEqual(load.call_count, 1)
                self.assertEqual(results, [users[uid] for uid in ids])
                await CompetitionMembership.objects.filter(pk=membership.pk).aupdate(is_active=False)
                self.assertFalse((await consumers._push_access(comp.pk, member.pk))[1])
                self.assertTrue((await consumers._push_access(None, member.pk))[1])
                self.assertEqual(load.call_count, 3)

        async_to_sync(run)()

    def test_resource_changed_subscribe_and_replay(self):
        """资源变更广播：订阅 comp_<cid> 分组 → 收 resource:changed；lastSeq 断线重放。"""
        from asgiref.sync import sync_to_async

        from apps.common.broadcast import emit_resource_changed

        user = User.objects.create_user(
            username='ws_user4', password='x' * 12, is_superuser=True)
        token = self._token_for(user)

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications?token={token}')
            connected, _code = await communicator.connect()
            self.assertTrue(connected)

            await communicator.send_json_to({'type': 'subscribe', 'competitionId': 42})
            ack = await communicator.receive_json_from(timeout=5)
            self.assertEqual(ack.get('type'), 'resource:subscribed')

            layer = get_channel_layer()
            await layer.group_send(
                'comp_42',
                {'type': 'resource.changed', 'seq': 7, 'resource': 'contracts',
                 'action': 'created', 'competitionId': 42,
                 'payload': {'id': 1}, 'ts': 'now'})
            event = await communicator.receive_json_from(timeout=5)
            self.assertEqual(event.get('type'), 'resource:changed')
            self.assertEqual(event.get('seq'), 7)
            self.assertEqual(event.get('resource'), 'contracts')

            # 断线重放：流水补两条，带 lastSeq=第一条的 seq 只补发其后的事件
            seq_a = await sync_to_async(emit_resource_changed)(
                42, 'contracts', 'created', {'id': 1})
            seq_b = await sync_to_async(emit_resource_changed)(
                42, 'contracts', 'updated', {'id': 1})
            self.assertIsNotNone(seq_a)
            self.assertGreater(seq_b, seq_a)
            await communicator.send_json_to(
                {'type': 'replay', 'competitionId': 42, 'lastSeq': seq_a})
            replay = await communicator.receive_json_from(timeout=5)
            self.assertEqual(replay.get('type'), 'resource:replay')
            seqs = [e.get('seq') for e in replay.get('events', [])]
            self.assertIn(seq_b, seqs)
            self.assertNotIn(seq_a, seqs)  # 增量：lastSeq 之前的不重放
            await communicator.disconnect()

        async_to_sync(run)()

    def test_non_member_cannot_replay_competition_events(self):
        """回归：未加入比赛的用户 replay 也要被拒，不能借重放读取别人的事件。"""
        from asgiref.sync import sync_to_async

        from apps.common.broadcast import emit_resource_changed

        user = User.objects.create_user(username='ws_outsider', password='x' * 12)
        token = self._token_for(user)

        async def run():
            await sync_to_async(emit_resource_changed)(
                42, 'basedata', 'created', {'path': '/api/competitions/42/basedata/x'})
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications?token={token}')
            connected, _code = await communicator.connect()
            self.assertTrue(connected)

            await communicator.send_json_to({'type': 'replay', 'competitionId': 42, 'lastSeq': 0})
            denied = await communicator.receive_json_from(timeout=5)
            self.assertEqual(denied.get('type'), 'resource:denied')
            self.assertEqual(denied.get('competitionId'), 42)
            await communicator.disconnect()

        async_to_sync(run)()

    def test_global_scope_subscribe_and_replay(self):
        """系统级资源：连接即入 global 组；scope=global 订阅回执 + 断线 seq 重放。"""
        from asgiref.sync import sync_to_async

        from apps.common.broadcast import emit_resource_changed

        user = User.objects.create_user(username='ws_user5', password='x' * 12)
        token = self._token_for(user)

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications?token={token}')
            connected, _code = await communicator.connect()
            self.assertTrue(connected)

            # 无需额外鉴权即可订阅系统级作用域（连接时已入 global 组）
            await communicator.send_json_to({'type': 'subscribe', 'scope': 'global'})
            ack = await communicator.receive_json_from(timeout=5)
            self.assertEqual(ack.get('type'), 'resource:subscribed')
            self.assertEqual(ack.get('scope'), 'global')

            layer = get_channel_layer()
            await layer.group_send(
                'global',
                {'type': 'resource.changed', 'seq': 11, 'resource': 'users',
                 'action': 'created', 'competitionId': None, 'payload': {}, 'ts': 'now'})
            event = await communicator.receive_json_from(timeout=5)
            self.assertEqual(event.get('type'), 'resource:changed')
            self.assertEqual(event.get('resource'), 'users')
            self.assertIsNone(event.get('competitionId'))

            # 断线重放：global 作用域只补发系统级事件
            seq_a = await sync_to_async(emit_resource_changed)(
                None, 'users', 'updated', {'id': 1})
            self.assertIsNotNone(seq_a)
            await communicator.send_json_to(
                {'type': 'replay', 'scope': 'global', 'lastSeq': int(seq_a) - 1})
            replay = None
            for _ in range(4):  # 期间可能夹带 emit 自身的 resource:changed
                msg = await communicator.receive_json_from(timeout=5)
                if msg.get('type') == 'resource:replay':
                    replay = msg
                    break
            self.assertIsNotNone(replay)
            self.assertEqual(replay.get('scope'), 'global')
            self.assertIn(seq_a, [e.get('seq') for e in replay.get('events', [])])
            await communicator.disconnect()

        async_to_sync(run)()

    def test_expired_cursor_resets_only_requested_scope(self):
        from apps.global_.accounts.consumers import _replay_page
        from apps.global_.logs.models import BroadcastEvent

        def add(cid):
            return BroadcastEvent.objects.create(
                competition_id=cid, resource='contracts', action='updated').seq

        old = add(42)
        current = add(42)
        add(43)
        BroadcastEvent.objects.filter(pk=old).hard_delete()
        self.assertEqual(_replay_page(42, old, True)['resetSeq'], current)
        self.assertNotIn('resetSeq', _replay_page(42, current, True))
        self.assertEqual(_replay_page(42, old, False)['events'][0]['seq'], current)
        BroadcastEvent.objects.filter(pk=current).hard_delete()
        self.assertEqual(_replay_page(42, current, True)['resetSeq'], 0)

    def test_replay_has_more_pages(self):
        """重放单页 200 条：hasMore=true；带最后 seq 续拉后拿到剩余并结束。"""
        from django.utils import timezone

        from apps.global_.accounts.consumers import REPLAY_LIMIT
        from apps.global_.logs.models import BroadcastEvent

        user = User.objects.create_user(
            username='ws_user_more', password='x' * 12, is_superuser=True)
        token = self._token_for(user)
        now = timezone.now()
        BroadcastEvent.objects.bulk_create([
            BroadcastEvent(
                competition_id=42, resource='contracts', action='updated',
                payload={'i': i}, created_at=now)
            for i in range(REPLAY_LIMIT + 5)
        ])

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications?token={token}')
            connected, _code = await communicator.connect()
            self.assertTrue(connected)

            await communicator.send_json_to({'type': 'subscribe', 'competitionId': 42})
            ack = await communicator.receive_json_from(timeout=5)
            self.assertEqual(ack.get('type'), 'resource:subscribed')

            await communicator.send_json_to(
                {'type': 'replay', 'competitionId': 42, 'lastSeq': 0})
            first = await communicator.receive_json_from(timeout=5)
            self.assertEqual(first.get('type'), 'resource:replay')
            self.assertEqual(len(first.get('events', [])), REPLAY_LIMIT)
            self.assertTrue(first.get('hasMore'))

            last_seq = first['events'][-1]['seq']
            await communicator.send_json_to(
                {'type': 'replay', 'competitionId': 42, 'lastSeq': last_seq})
            second = await communicator.receive_json_from(timeout=5)
            self.assertEqual(second.get('type'), 'resource:replay')
            self.assertEqual(len(second.get('events', [])), 5)
            self.assertFalse(second.get('hasMore'))
            await communicator.disconnect()

        async_to_sync(run)()
