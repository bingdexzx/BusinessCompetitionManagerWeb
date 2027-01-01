"""WebSocket 实时通知：端点 ``/ws/notifications?token=<access>``（JWT + tokenVersion 校验）。

连上后入 ``user_<id>``（个人通知）与 ``global``（系统级资源变更）分组；按比赛订阅
``comp_<cid>`` 后收该比赛资源变更。连接/断开写网络日志（method=WS）。"""

import asyncio
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from apps.common.broadcast import GLOBAL_GROUP
from apps.common.devices import parse_user_agent

logger = logging.getLogger(__name__)

# 单次重放上限：与 apps.common.broadcast.events_since 的默认 limit 对齐。
# 多取 1 条只用于判断“后面还有”，返回给客户端的仍是 REPLAY_LIMIT 条。
REPLAY_LIMIT = 200


def _is_global_scope(content: dict, cid: int) -> bool:
    return str(content.get('scope') or '').strip().lower() == GLOBAL_GROUP or not cid


def _replay_page(cid, last_seq, allow_reset):
    """序号跨比赛共享，不能通过相邻序号之差判断是否丢失事件。"""
    from apps.common.broadcast import events_since
    from apps.global_.logs.models import BroadcastEvent

    page = {'type': 'resource:replay', 'competitionId': cid}
    if cid is None:
        page['scope'] = GLOBAL_GROUP
    events = events_since(cid, last_seq, REPLAY_LIMIT + 1)
    if allow_reset:
        history = BroadcastEvent.objects.filter(competition_id=cid)
        expired = last_seq and not history.filter(seq=last_seq).exists()
        # 新标签页不回放数万条旧操作，按最新位置重新读取当前页面。
        if expired or (not last_seq and len(events) > REPLAY_LIMIT):
            latest = history.order_by('-seq').values_list('seq', flat=True).first() or 0
            return dict(page, events=[], hasMore=False, resetSeq=latest)
    return dict(page, events=events[:REPLAY_LIMIT], hasMore=len(events) > REPLAY_LIMIT)


# 同一事件循环、同一比赛的广播合并查询。查询开始前摘除队列，
# 之后抵达的事件必须重新鉴权，不能沿用撤权之前的结果。
_push_batches = {}


def _load_push_access(cid, user_ids):
    from django.contrib.auth import get_user_model
    from django.db.models import Exists, OuterRef

    from apps.global_.memberships.models import CompetitionMembership

    users = get_user_model().objects.filter(pk__in=user_ids, is_active=True)
    if cid:
        # user_company_ids 也要求有效比赛身份，超管除外。
        members = CompetitionMembership.objects.filter(
            user_id=OuterRef('pk'), competition_id=cid, is_active=True)
        rows = users.annotate(member=Exists(members)).values_list(
            'pk', 'token_version', 'is_superuser', 'member')
        return {uid: (version, admin or member) for uid, version, admin, member in rows}
    return {uid: (version, True) for uid, version in users.values_list('pk', 'token_version')}


async def _resolve_push_batch(key):
    waiting = _push_batches.pop(key)
    try:
        access = await database_sync_to_async(_load_push_access)(key[1], list(waiting))
    except Exception as exc:
        for future in waiting.values():
            if not future.done():
                future.set_exception(exc)
        return
    for uid, future in waiting.items():
        if not future.done():
            future.set_result(access.get(uid))


async def _push_access(cid, uid):
    loop = asyncio.get_running_loop()
    key = (loop, cid)
    if key not in _push_batches:
        _push_batches[key] = {}
        loop.call_later(0.005, lambda: loop.create_task(_resolve_push_batch(key)))
    waiting = _push_batches[key]
    if uid not in waiting:
        waiting[uid] = loop.create_future()
    # 同账号多个标签页共享查询；单个连接断开不能取消其他设备的结果。
    return await asyncio.shield(waiting[uid])


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    """个人通知推送通道（合同确认提醒 / 修改审核 / 补录审核 / 结算完成等）。"""

    async def connect(self):
        self.user = await self._authenticate()
        if self.user is None:
            await self.close(code=4401)  # 未授权
            return
        self.group_name = f'user_{self.user.id}'
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        # 系统级资源变更（全局库）：所有登录连接默认订阅，无需额外鉴权
        await self.channel_layer.group_add(GLOBAL_GROUP, self.channel_name)
        self._competition_ids = set()
        await self.accept()
        # 长连接超过 PG channel layer 的分组过期时间后会静默收不到推送；定时续期。
        self._renew_task = asyncio.create_task(self._renew_groups())
        await database_sync_to_async(self._log_ws)('WS_CONNECT', 101)

    async def disconnect(self, code):
        renew_task = getattr(self, '_renew_task', None)
        if renew_task is not None:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
            self._renew_task = None
        if getattr(self, 'user', None) is not None:
            for cid in list(self._competition_ids):
                await self._leave(cid)
            await self.channel_layer.group_discard(self.group_name, self.channel_name)
            await self.channel_layer.group_discard(GLOBAL_GROUP, self.channel_name)
            await database_sync_to_async(self._log_ws)('WS_DISCONNECT', code or 1000)

    async def _leave(self, cid):
        self._competition_ids.discard(cid)
        await self.channel_layer.group_discard(f'comp_{cid}', self.channel_name)

    async def _session_valid(self):
        from django.contrib.auth import get_user_model

        user = await get_user_model().objects.filter(
            pk=self.user.pk, is_active=True, token_version=self.user.token_version,
        ).afirst()
        if user is None:
            await self.close(code=4401)
            return False
        self.user = user
        return True

    async def _check_access(self, cid):
        if await self._can_access_competition(cid):
            return True
        if cid in self._competition_ids:
            await self._leave(cid)
        await self.send_json({'type': 'resource:denied', 'competitionId': cid})
        return False

    async def receive_json(self, content, **kwargs):
        if not isinstance(content, dict) or not await self._session_valid():
            return
        try:
            cid = int(content.get('competitionId') or 0)
            last_seq = int(content.get('lastSeq') or 0)
            if not (0 <= cid < 2**63 and 0 <= last_seq < 2**63):
                return
        except (ValueError, TypeError, OverflowError):
            return
        if content.get('type') == 'ping':
            await self.send_json({'type': 'pong'})
            return
        # 资源变更订阅：scope=global 或 competitionId=<cid>
        if content.get('type') == 'subscribe':
            if _is_global_scope(content, cid):
                await self.send_json(
                    {'type': 'resource:subscribed', 'scope': GLOBAL_GROUP, 'competitionId': None})
                return
            await self._subscribe(cid)
            return
        if content.get('type') == 'unsubscribe':
            if cid:
                await self._leave(cid)
                await self.send_json({'type': 'resource:unsubscribed', 'competitionId': cid})
            return
        if content.get('type') == 'replay':
            scope = None if _is_global_scope(content, cid) else cid
            if scope and not await self._check_access(scope):
                return
            page = await database_sync_to_async(_replay_page)(
                scope, last_seq, content.get('allowReset') is True)
            await self.send_json(page)

    async def _subscribe(self, competition_id: int):
        """订阅某比赛的资源变更广播（须有读权限：成员 / 可操作公司 / 系统超级管理员）。

        门禁口径必须与 HTTP 读接口一致，否则能读却订阅被拒，页面读得到、实时刷不动。"""
        if not competition_id:
            return

        if not await self._check_access(competition_id):
            return
        await self.channel_layer.group_add(f'comp_{competition_id}', self.channel_name)
        self._competition_ids.add(competition_id)
        await self.send_json({'type': 'resource:subscribed', 'competitionId': competition_id})

    async def _renew_groups(self):
        """定期续期本连接的用户/全局/已订阅比赛分组，避免长连接静默过期。"""
        expiry = float(getattr(self.channel_layer, 'group_expiry', 86400) or 86400)
        interval = max(60.0, min(expiry / 2.0, 6 * 3600.0))
        try:
            while True:
                await asyncio.sleep(interval)
                try:
                    if not await self._session_valid():
                        return
                    await self.channel_layer.group_add(self.group_name, self.channel_name)
                    await self.channel_layer.group_add(GLOBAL_GROUP, self.channel_name)
                    for cid in list(self._competition_ids):
                        if not await self._check_access(cid):
                            continue
                        await self.channel_layer.group_add(
                            f'comp_{cid}', self.channel_name)
                except Exception:  # noqa: BLE001 —— 单次续期失败下轮再试
                    logger.debug(
                        'WebSocket 分组续期失败 channel=%s',
                        self.channel_name, exc_info=True,
                    )
        except asyncio.CancelledError:
            raise

    async def _can_access_competition(self, competition_id: int) -> bool:
        """比赛读权限（订阅与断线重放共用）：成员 / 可见公司 / 系统超级管理员。"""
        if not competition_id:
            return False

        def _allowed():
            from apps.common.authority import user_company_ids
            from apps.common.permissions import get_membership

            if self.user.is_superuser or get_membership(self.user, competition_id):
                return True
            return bool(user_company_ids(self.user, competition_id))

        return await database_sync_to_async(_allowed)()

    async def _allow_push(self, cid=None):
        result = await _push_access(cid, self.user.pk)
        if result is None or result[0] != self.user.token_version:
            await self.close(code=4401)
            return False
        if not result[1]:
            await self._leave(cid)
            await self.send_json({'type': 'resource:denied', 'competitionId': cid})
            return False
        return True

    async def resource_changed(self, event):
        """group_send 资源变更信号入口（apps.common.broadcast.emit_resource_changed）。"""
        cid = event.get('competitionId')
        if cid and cid not in self._competition_ids:
            return
        if not await self._allow_push(cid):
            return
        await self.send_json({
            'type': 'resource:changed',
            'seq': event.get('seq'),
            'resource': event.get('resource'),
            'action': event.get('action'),
            'competitionId': event.get('competitionId'),
            'payload': event.get('payload') or {},
            'ts': event.get('ts'),
        })

    async def user_notification(self, event):
        """group_send 消息入口（messages.services._push 使用同一 type）。"""
        payload = event.get('payload') or {}
        cid = payload.get('competitionId') if payload.get('type') == 'stock-updated' else None
        if await self._allow_push(cid):
            await self.send_json(payload)

    async def _authenticate(self):
        from urllib.parse import parse_qs

        from asgiref.sync import sync_to_async
        from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
        from rest_framework_simplejwt.tokens import AccessToken

        query = parse_qs(self.scope.get('query_string', b'').decode())
        raw = (query.get('token') or [''])[0]
        if not raw:
            return None

        def _load_user():
            from django.contrib.auth import get_user_model
            try:
                validated = AccessToken(raw)
                user_id = validated.get('user_id') or validated.get('uid')
                user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
                if user is None:
                    return None
                token_version = validated.get('tv')
                if token_version is not None and int(token_version) != user.token_version:
                    return None
                return user
            except (InvalidToken, TokenError, ValueError):
                return None

        return await sync_to_async(_load_user)()

    def _log_ws(self, event: str, status: int):
        from apps.global_.logs.models import NetworkLog

        headers = {k.decode(): v.decode() for k, v in self.scope.get('headers', [])}
        ua = headers.get('user-agent', '')
        parsed = parse_user_agent(ua)
        snapshot = {
            'ua': ua[:500],
            'os': parsed['os'],
            'browser': parsed['browser'],
            'screen': headers.get('x-device-screen', ''),
            'ip': self._client_ip(),
        }
        try:
            NetworkLog.objects.create(
                trace_id=headers.get('x-trace-id', '') or '',
                user=getattr(self, 'user', None),
                device_snapshot=snapshot,
                method='WS',
                path=f'/ws/notifications [{event}]',
                status=status,
                ip=snapshot['ip'] or None,
            )
        except Exception:
            logger.debug('WS 网络日志写入失败', exc_info=True)

    def _client_ip(self) -> str:
        client = self.scope.get('client') or ('', 0)
        return client[0] or ''
