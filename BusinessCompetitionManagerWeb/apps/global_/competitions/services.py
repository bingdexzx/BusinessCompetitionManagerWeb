"""比赛元数据服务：创建比赛 + 自动建库（创建即建库）。"""

from django.db import transaction
from django.utils import timezone

from apps.competition import provisioning
from apps.global_.competitions.models import Competition, CompetitionStatusEvent, StockAdvanceSchedule

STATUS_ORDER = [
    Competition.Status.CREATED,
    Competition.Status.PACKAGE_IMPORTED,
    Competition.Status.ENROLLING,
    Competition.Status.RUNNING,
    Competition.Status.SETTLING,
    Competition.Status.CLOSED,
]


def _log_status(competition, *, from_status, to_status, action, actor, note=''):
    if from_status == Competition.Status.RUNNING and to_status != from_status:
        StockAdvanceSchedule.objects.filter(competition=competition).update(next_at=None, last_error='')
    CompetitionStatusEvent.objects.create(
        competition=competition,
        from_status=from_status,
        to_status=to_status,
        action=action,
        note=note or '',
        actor_id=getattr(actor, 'id', None),
        actor_username=getattr(actor, 'username', ''),
    )


def transition_competition(competition, target, *, actor=None, note=''):
    """前向推进生命周期并写状态审计（加锁避免并发跳转）。"""
    if target not in Competition.Status.values:
        raise ValueError(f'未知状态：{target}')
    with transaction.atomic():
        locked = Competition.objects.select_for_update().get(pk=competition.pk)
        current = locked.status
        if not locked.can_transition_to(target):
            raise ValueError(f'不允许从 {current} 转移到 {target}')
        locked.status = target
        locked.save(update_fields=['status', 'updated_at'])
        _log_status(locked, from_status=current, to_status=target,
                    action='TRANSITION', actor=actor, note=note)
    return locked


def rollback_competition(competition, target, *, actor, note=''):
    """受控回退到更早的状态（只允许向前状态列表中的前序状态），留审计。"""
    if target not in Competition.Status.values:
        raise ValueError(f'未知状态：{target}')
    with transaction.atomic():
        locked = Competition.objects.select_for_update().get(pk=competition.pk)
        current = locked.status
        if current not in STATUS_ORDER or target not in STATUS_ORDER:
            raise ValueError('状态不可回退')
        if STATUS_ORDER.index(target) >= STATUS_ORDER.index(current):
            raise ValueError(f'只能回退到更早状态，当前 {current}')
        locked.status = target
        locked.rules_frozen = False
        locked.rules_frozen_at = None
        locked.save(update_fields=['status', 'rules_frozen', 'rules_frozen_at', 'updated_at'])
        _log_status(locked, from_status=current, to_status=target,
                    action='ROLLBACK', actor=actor, note=note)
    return locked


def cancel_competition(competition, *, actor, note=''):
    """取消比赛：状态置 CLOSED，审计标记 CANCEL（终态仍可保留数据）。"""
    with transaction.atomic():
        locked = Competition.objects.select_for_update().get(pk=competition.pk)
        if locked.status == Competition.Status.CLOSED:
            raise ValueError('比赛已结束/已取消')
        current = locked.status
        locked.status = Competition.Status.CLOSED
        locked.rules_frozen = False
        locked.rules_frozen_at = None
        locked.save(update_fields=['status', 'rules_frozen', 'rules_frozen_at', 'updated_at'])
        _log_status(locked, from_status=current, to_status=Competition.Status.CLOSED,
                    action='CANCEL', actor=actor, note=note)
    return locked


@transaction.atomic
def create_competition(*, name, created_by, cover_image='', host_firms=None,
                       location='', staffing_info='', code='',
                       ticket_image='') -> Competition:
    """创建比赛记录并自动创建该比赛专属数据库。"""
    competition = Competition(
        name=name,
        code=code or f'C{timezone.now().year % 100:02d}{Competition.objects.count() + 1:04d}',
        cover_image=cover_image,
        ticket_image=ticket_image,
        location=location,
        staffing_info=staffing_info,
        created_by=created_by,
    )
    competition.save()
    if host_firms:
        competition.host_firms.set(host_firms)
    competition.db_name = provisioning.competition_db_name(competition.pk)
    competition.save(update_fields=['db_name'])
    provisioning.create_competition_database(competition.db_name)
    return competition
