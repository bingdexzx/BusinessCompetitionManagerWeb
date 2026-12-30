"""股票自动推进。全局库管理计划，比赛库沿用手动推进的撮合事务。"""

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.common import context as ctx
from apps.common.authority import can_manage_competition
from apps.common.broadcast import emit_resource_changed_after_commit
from apps.competition import provisioning
from apps.global_.competitions.models import Competition, StockAdvanceSchedule

from .engine import StockError, advance_round
from .models import Stock

logger = logging.getLogger(__name__)


def schedule_data(plan):
    return {
        'enabled': bool(plan and plan.next_at),
        'intervalSeconds': plan.interval_seconds if plan else 60,
        'nextAt': plan.next_at.isoformat() if plan and plan.next_at else None,
        'serverTime': timezone.now().isoformat(),
        'lastError': plan.last_error if plan else '',
    }


def _check_competition(competition):
    if competition.archived_at or competition.status != Competition.Status.RUNNING:
        raise StockError('仅进行中的比赛可自动推进')
    if competition.rules_frozen:
        raise StockError('比赛规则已冻结，自动推进已停止', 423)


@transaction.atomic
def configure(cid, operator, enabled, interval):
    competition = Competition.objects.select_for_update().get(pk=cid)
    plan = StockAdvanceSchedule.objects.filter(competition_id=cid).first()
    if not enabled:
        if plan:
            plan.next_at = None
            plan.last_error = ''
            plan.save(update_fields=['next_at', 'last_error'])
        return schedule_data(plan)
    _check_competition(competition)
    if type(interval) is not int or not 10 <= interval <= 86400:
        raise StockError('推进间隔须为 10 至 86400 秒的整数')
    if plan and plan.next_at:
        raise StockError('自动推进已开启，请先停止再调整间隔', 409)
    current = Stock.objects.aggregate(latest=Max('round'))['latest']
    if current is None:
        raise StockError('请先添加股票')
    if not plan:
        plan = StockAdvanceSchedule(competition=competition)
    plan.operator_id = operator.pk
    plan.interval_seconds = interval
    plan.expected_round = current
    plan.next_at = timezone.now() + timedelta(seconds=interval)
    plan.last_error = ''
    plan.save()
    return schedule_data(plan)


@transaction.atomic
def manual_advance(competition_id, **kwargs):
    Competition.objects.select_for_update().get(pk=competition_id)
    if StockAdvanceSchedule.objects.filter(competition_id=competition_id, next_at__isnull=False).exists():
        raise StockError('请先停止自动推进，再手动推进轮次', 409)
    return advance_round(competition_id=competition_id, **kwargs)


@transaction.atomic
def _run_one(cid):
    # 与手动推进、开关计划和比赛状态变更共用行锁，其他 worker 跳过已认领的比赛。
    competition = Competition.objects.select_for_update(skip_locked=True).filter(pk=cid).first()
    if not competition:
        return
    plan = StockAdvanceSchedule.objects.filter(competition_id=cid, next_at__lte=timezone.now()).first()
    if not plan:
        return
    previous = ctx.get_competition_id(), ctx.get_competition_alias()
    try:
        _check_competition(competition)
        operator = get_user_model().objects.filter(pk=plan.operator_id, is_active=True).first()
        if not can_manage_competition(operator, cid):
            raise StockError('开启人的管理权限已失效')
        ctx.set_competition_context(cid, provisioning.ensure_competition_db(competition.db_name))
        # 比赛库已提交而计划尚未更新时，expected_round 会阻止重试重复撮合。
        result = advance_round(competition_id=cid, operator=operator, expected_round=plan.expected_round)
        if not result['results']:
            raise StockError('没有可推进的股票')
        plan.expected_round = max(row['round'] for row in result['results'])
        # 按本轮完成时间重新计时，停机期间错过的轮次不做连续补推。
        plan.next_at = timezone.now() + timedelta(seconds=plan.interval_seconds)
    except StockError as exc:
        plan.next_at = None
        plan.last_error = str(exc)[:240]
    except Exception:
        logger.exception('自动推进失败 competition=%s', cid)
        plan.next_at = None
        plan.last_error = '推进失败，请核对当前轮次和后台日志后重新开启'
    finally:
        if previous[1]:
            ctx.set_competition_context(*previous)
        else:
            ctx.clear_competition_context()
    plan.save(update_fields=['expected_round', 'next_at', 'last_error'])
    emit_resource_changed_after_commit(cid, 'stock', 'updated', {'reason': 'auto-advance'}, using='default')


def run_due():
    ids = StockAdvanceSchedule.objects.filter(next_at__lte=timezone.now()).order_by(
        'next_at').values_list('competition_id', flat=True)[:50]
    for cid in list(ids):
        try:
            _run_one(cid)
        except Exception:
            logger.exception('股票推进计划处理失败 competition=%s', cid)
