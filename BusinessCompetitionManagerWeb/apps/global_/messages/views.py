"""站内信 API（系统级，独立于比赛）。

- 收件箱 / 发件箱 / 已读 / 全部已读；
- **发送已关闭**：管理员与参赛选手均不可发信，仅保留历史查看；
- 通讯录（`GET /api/messages/address-book`）：只读，供历史/运维查询。
"""

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.global_.memberships.models import CompetitionMembership
from apps.global_.messages.models import Message, MessageRecipient
from apps.common.errors import api_error

User = get_user_model()


def _message_data(m: Message) -> dict:
    return {
        'id': m.id,
        'kind': m.kind,
        'kindLabel': m.get_kind_display(),
        'title': m.title,
        'body': m.body,
        'payload': m.payload or {},
        'competitionId': m.competition_id,
        'senderId': m.sender_id,
        'senderName': m.sender_name or (m.sender.username if m.sender else '系统'),
        'readAt': None,
        'createdAt': m.created_at.isoformat(),
    }


def _inbox_item(recipient: MessageRecipient) -> dict:
    m = recipient.message
    data = _message_data(m)
    data['recipientId'] = recipient.id  # 已读操作按收件人记录定位
    data['readAt'] = recipient.read_at.isoformat() if recipient.read_at else None
    return data


class InboxView(APIView):
    """我的收件箱（站内信/公告/系统通知统一收件箱）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = MessageRecipient.objects.filter(user=request.user).select_related('message', 'message__sender')
        if request.query_params.get('unread') == '1':
            qs = qs.filter(read_at__isnull=True)
        kind = request.query_params.get('kind')
        if kind:
            qs = qs.filter(message__kind=kind.upper())
        try:
            raw_limit = request.query_params.get('limit')
            raw_offset = request.query_params.get('offset')
            limit = int(raw_limit) if raw_limit not in (None, '') else 50
            offset = int(raw_offset) if raw_offset not in (None, '') else 0
        except (TypeError, ValueError):
            return api_error('分页参数无效')
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        total = qs.count()
        rows = qs.order_by('-message__created_at')[offset:offset + limit]
        return Response({
            'total': total,
            'unread': MessageRecipient.objects.filter(user=request.user, read_at__isnull=True).count(),
            'items': [_inbox_item(r) for r in rows],
        })


class SentView(APIView):
    """我发送的站内信。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Message.objects.filter(sender=request.user).prefetch_related('recipients')
        rows = qs.order_by('-created_at')[:100]
        out = []
        for m in rows:
            data = _message_data(m)
            data['recipients'] = [
                {'userId': r.user_id, 'username': r.user.username,
                 'readAt': r.read_at.isoformat() if r.read_at else None}
                for r in m.recipients.select_related('user')
            ]
            out.append(data)
        return Response(out)


class SendView(APIView):
    """发送站内信：消息中心只读，任何角色都返回 403。"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        return api_error('消息中心已关闭发送功能，仅支持查看历史消息', 403)


class ReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        recipient = MessageRecipient.objects.filter(pk=pk, user=request.user).first()
        if recipient and recipient.read_at is None:
            recipient.read_at = timezone.now()
            recipient.save(update_fields=['read_at'])
            from .services import notify_read
            notify_read(request.user.pk)
        return Response({'ok': True})


class ReadAllView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        count = MessageRecipient.objects.filter(
            user=request.user, read_at__isnull=True,
        ).update(read_at=timezone.now())
        if count:
            from .services import notify_read
            notify_read(request.user.pk)
        return Response({'ok': True, 'updated': count})


class AddressBookView(APIView):
    """收件人多选框数据：比赛（选中=全员）+ 个人（自动去重）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.is_superuser:
            from apps.global_.competitions.models import Competition
            competitions = [
                {'id': c.id, 'name': c.name,
                 'memberCount': CompetitionMembership.objects.filter(
                     competition=c, is_active=True).count()}
                for c in Competition.objects.all().order_by('-created_at')[:200]
            ]
            users = [
                {'id': u.id, 'username': u.username, 'displayName': u.display_name}
                for u in User.objects.filter(is_active=True).order_by('username')[:500]
            ]
        else:
            my_comp_ids = list(CompetitionMembership.objects.filter(
                user=request.user, is_active=True).values_list('competition_id', flat=True))
            from apps.global_.competitions.models import Competition
            competitions = [
                {'id': c.id, 'name': c.name,
                 'memberCount': CompetitionMembership.objects.filter(
                     competition=c, is_active=True).count()}
                for c in Competition.objects.filter(pk__in=my_comp_ids).order_by('-created_at')
            ]
            # 可选个人：与我同比赛的成员（含我自己）
            user_ids = set(CompetitionMembership.objects.filter(
                competition_id__in=my_comp_ids, is_active=True,
            ).values_list('user_id', flat=True))
            user_ids.add(request.user.id)
            users = [
                {'id': u.id, 'username': u.username, 'displayName': u.display_name}
                for u in User.objects.filter(pk__in=user_ids, is_active=True).order_by('username')
            ]
        return Response({'competitions': competitions, 'users': users})
