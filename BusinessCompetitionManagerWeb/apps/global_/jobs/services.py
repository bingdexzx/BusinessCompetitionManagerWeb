"""后台任务服务：入队、消费、进度回报（不依赖 Redis/Celery）。"""

from datetime import timedelta
import logging

from django.db import transaction
from django.utils import timezone

from apps.global_.jobs.models import BackgroundJob

logger = logging.getLogger(__name__)

SUPPORTED_KINDS = {choice.value for choice in BackgroundJob.Kind}
# worker 崩溃后任务会停在 RUNNING；超过该时长仍无结果则回收，避免阻塞同类型新任务。
STALE_RUNNING_HOURS = 6


class JobError(Exception):
    pass


def _recover_stale_running_jobs(now=None) -> int:
    """回收超过阈值仍停在 RUNNING 的任务，并释放其占用的规则冻结。"""
    from apps.global_.competitions.models import Competition
    from apps.global_.packages.models import PackageChangeRequest

    now = now or timezone.now()
    cutoff = now - timedelta(hours=STALE_RUNNING_HOURS)
    stale = list(
        BackgroundJob.objects.using('default')
        .filter(status=BackgroundJob.Status.RUNNING, started_at__lt=cutoff)
    )
    for job in stale:
        error = f'任务超时未完成，已自动回收（超过 {STALE_RUNNING_HOURS} 小时）'
        job.status = BackgroundJob.Status.FAILED
        job.message = '执行超时'
        job.error = error
        job.finished_at = now
        job.save(update_fields=['status', 'message', 'error', 'finished_at'])

        if job.kind == BackgroundJob.Kind.PACKAGE_IMPORT:
            Competition.objects.using('default').filter(
                pk=job.competition_id, rules_frozen_at=job.started_at,
            ).update(rules_frozen=False, rules_frozen_at=None)
        if job.kind == BackgroundJob.Kind.PACKAGE_CHANGE_IMPORT:
            request_id = int((job.payload or {}).get('requestId') or 0)
            if request_id:
                change = (PackageChangeRequest.objects.using('default')
                          .filter(pk=request_id).first())
                if change is not None and change.status == PackageChangeRequest.Status.APPROVED:
                    change.status = PackageChangeRequest.Status.FAILED
                    change.import_report = {
                        **(change.import_report or {}),
                        'errors': ['后台任务超时未完成，已自动标记失败'],
                    }
                    change.finished_at = now
                    change.save(update_fields=['status', 'import_report', 'finished_at'])
                    Competition.objects.using('default').filter(
                        pk=change.competition_id, rules_frozen=True,
                    ).update(rules_frozen=False, rules_frozen_at=None)
                    try:
                        from apps.common.broadcast import emit_resource_changed

                        emit_resource_changed(
                            change.competition_id, 'packages', 'updated',
                            {'requestId': change.id, 'reason': 'job-stale'})
                    except Exception:
                        logger.debug('回收僵死任务广播失败', exc_info=True)
    return len(stale)


def force_unfreeze(competition_id: int, *, operator=None, reason: str = '') -> dict:
    """强制解冻（拷问决策④）：worker 停摆/任务积压导致比赛永久 423 时的人工止血出口。

    仅系统超级管理员可调。解除规则冻结 + 把该比赛待执行/执行中的比赛包导入任务
    标 FAILED（关联的 APPROVED 变更申请同步标 FAILED），并广播刷新。
    """
    from apps.global_.competitions.models import Competition
    from apps.global_.packages.models import PackageChangeRequest

    now = timezone.now()
    failed_jobs = 0
    unfrozen = False
    with transaction.atomic(using='default'):
        competition = (Competition.objects.using('default')
                       .select_for_update().filter(pk=competition_id).first())
        if competition is None:
            raise JobError('比赛不存在')
        stuck_jobs = list(
            BackgroundJob.objects.using('default')
            .select_for_update()
            .filter(competition_id=competition_id,
                    kind__in=[BackgroundJob.Kind.PACKAGE_IMPORT,
                              BackgroundJob.Kind.PACKAGE_CHANGE_IMPORT],
                    status__in=[BackgroundJob.Status.PENDING,
                                BackgroundJob.Status.RUNNING])
        )
        for job in stuck_jobs:
            job.status = BackgroundJob.Status.FAILED
            job.message = '管理员强制解冻'
            job.error = '导入任务被管理员强制终止（人工解除规则冻结）'
            job.finished_at = now
            job.save(update_fields=['status', 'message', 'error', 'finished_at'])
            failed_jobs += 1
            if job.kind != BackgroundJob.Kind.PACKAGE_CHANGE_IMPORT:
                continue
            request_id = int((job.payload or {}).get('requestId') or 0)
            if not request_id:
                continue
            change = (PackageChangeRequest.objects.using('default')
                      .filter(pk=request_id).first())
            if change is not None and change.status == PackageChangeRequest.Status.APPROVED:
                change.status = PackageChangeRequest.Status.FAILED
                change.import_report = {
                    **(change.import_report or {}),
                    'errors': ['导入任务被管理员强制终止（人工解除规则冻结）'],
                }
                change.finished_at = now
                change.save(update_fields=['status', 'import_report', 'finished_at'])
        if competition.rules_frozen:
            competition.rules_frozen = False
            competition.rules_frozen_at = None
            competition.save(update_fields=['rules_frozen', 'rules_frozen_at', 'updated_at'])
            unfrozen = True
    try:
        from apps.common.broadcast import emit_resource_changed

        emit_resource_changed(competition_id, 'packages', 'updated',
                              {'reason': 'force-unfreeze'})
    except Exception:
        logger.debug('强制解冻广播失败', exc_info=True)
    logger.warning(
        '[jobs] 竞赛 %s 强制解冻：解冻=%s 终止任务=%s 操作者=%s 原因=%s',
        competition_id, unfrozen, failed_jobs,
        getattr(operator, 'username', '') or '-', reason or '-')
    return {'unfrozen': unfrozen, 'failedJobs': failed_jobs}


def enqueue(*, kind: str, competition_id: int, user=None, payload: dict | None = None,
            dedupe: bool = True):
    """入队；默认同类型同比赛已有待执行/执行中的任务时直接复用（防重复点击）。"""
    if kind not in SUPPORTED_KINDS:
        raise JobError(f'不支持的任务类型：{kind}')
    _recover_stale_running_jobs()
    from apps.global_.competitions.models import Competition

    with transaction.atomic(using='default'):
        # 锁比赛行，串行化同一比赛的入队检查，避免并发点击建出重复任务。
        Competition.objects.using('default').select_for_update().filter(
            pk=competition_id).first()
        if dedupe:
            existing = (BackgroundJob.objects.using('default')
                        .filter(kind=kind, competition_id=competition_id,
                                status__in=[BackgroundJob.Status.PENDING,
                                            BackgroundJob.Status.RUNNING])
                        .order_by('-id').first())
            if existing is not None:
                return existing
        return BackgroundJob.objects.using('default').create(
            kind=kind, competition_id=competition_id,
            payload=payload or {},
            created_by=getattr(user, 'id', None),
            created_by_username=getattr(user, 'username', ''),
        )


def serialize(job: BackgroundJob) -> dict:
    return {
        'id': job.id,
        'kind': job.kind,
        'kindLabel': job.get_kind_display(),
        'status': job.status,
        'statusLabel': job.get_status_display(),
        'progress': job.progress,
        'message': job.message,
        'result': job.result,
        'error': job.error,
        'createdAt': job.created_at.isoformat(),
        'startedAt': job.started_at.isoformat() if job.started_at else None,
        'finishedAt': job.finished_at.isoformat() if job.finished_at else None,
    }


def _run_settlement(job: BackgroundJob) -> dict:
    from apps.competition.settlement import services as settlement_services

    job.progress = 30
    job.message = '正在计算得分'
    job.save(update_fields=['progress', 'message'])
    from apps.global_.competitions.models import Competition

    competition = Competition.objects.using('default').get(pk=job.competition_id)
    run = settlement_services.run_settlement(competition=competition)
    return {'runId': run.id, 'entries': len((run.result or {}).get('entries') or [])}


def _run_fiscal_open(job: BackgroundJob) -> dict:
    from apps.competition.fiscal import services as fiscal_services

    job.progress = 30
    job.message = '正在开启财年并跑定时器'
    job.save(update_fields=['progress', 'message'])
    year = fiscal_services.open_fiscal_year(user=None)
    return {'fiscalYearId': year.id, 'year': year.year}


def _run_fiscal_close(job: BackgroundJob) -> dict:
    from apps.competition.fiscal import services as fiscal_services

    job.progress = 30
    job.message = '正在结束财年并备份'
    job.save(update_fields=['progress', 'message'])
    year = fiscal_services.close_fiscal_year(user=None)
    return {'fiscalYearId': year.id, 'year': year.year}


def _run_package_import(job: BackgroundJob) -> dict:
    """后台导入比赛包：zip 已落盘（packages/pending/），这里跑完整导入流程。"""
    from django.core.files.storage import default_storage

    from apps.global_.packages import importer

    stored = str((job.payload or {}).get('storedPath') or '')
    file_name = str((job.payload or {}).get('fileName') or 'package.zip')
    if not stored or not default_storage.exists(stored):
        raise JobError('待导入的比赛包文件已不存在')

    job.progress = 20
    job.message = '正在解析与建库'
    job.save(update_fields=['progress', 'message'])

    from django.contrib.auth import get_user_model

    user = None
    if job.created_by:
        user = get_user_model().objects.using('default').filter(pk=job.created_by).first()
    try:
        package = importer.import_directly(
            competition_id=job.competition_id, zip_path=default_storage.path(stored),
            file_name=file_name, user=user, started_at=job.started_at)
    finally:
        try:
            default_storage.delete(stored)
        except Exception:
            logger.debug('临时包文件清理失败', exc_info=True)
    return {'packageId': package.id, 'status': package.status}


def _run_package_change(job: BackgroundJob) -> dict:
    """审批通过后的规则变更导入：导入结束（成功或失败）都解除冻结。"""
    from django.core.files.storage import default_storage
    from django.utils import timezone

    from apps.global_.competitions.models import Competition
    from apps.global_.packages import importer
    from apps.global_.packages.models import PackageChangeRequest

    payload = job.payload or {}
    request_id = int(payload.get('requestId') or 0)
    change = PackageChangeRequest.objects.using('default').filter(pk=request_id).first()
    if change is None:
        raise JobError('规则变更申请不存在')

    stored = str(payload.get('storedPath') or change.file_path or '')
    file_name = str(payload.get('fileName') or change.file_name or 'package.zip')
    competition = Competition.objects.using('default').get(pk=change.competition_id)

    job.progress = 20
    job.message = '正在导入审批通过的比赛包'
    job.save(update_fields=['progress', 'message'])

    result = {}
    try:
        if not stored or not default_storage.exists(stored):
            raise JobError('待导入的比赛包文件已不存在')
        from django.contrib.auth import get_user_model

        user = None
        if job.created_by:
            user = get_user_model().objects.using('default').filter(pk=job.created_by).first()
        if not (user and user.is_active and user.is_superuser):
            raise JobError('仅系统超级管理员可导入比赛包')
        if competition.status == Competition.Status.CLOSED:
            raise JobError('比赛已结束，不允许重新导入比赛包')
        package = importer.import_package(
            competition=competition,
            zip_path=default_storage.path(stored),
            file_name=file_name,
            user=user,
        )
        change.status = PackageChangeRequest.Status.IMPORTED
        change.package = package
        change.import_report = package.import_report or {}
        result = {'packageId': package.id, 'status': package.status, 'requestId': change.id}
    except importer.ImportFailure as exc:
        change.status = PackageChangeRequest.Status.FAILED
        change.import_report = exc.report or {}
        raise
    except Exception:
        change.status = PackageChangeRequest.Status.FAILED
        raise
    finally:
        change.finished_at = timezone.now()
        change.save(update_fields=['status', 'package', 'import_report', 'finished_at'])
        Competition.objects.using('default').filter(pk=change.competition_id).update(
            rules_frozen=False, rules_frozen_at=None)
        try:
            default_storage.delete(stored)
        except Exception:
            logger.debug('规则变更包临时文件清理失败', exc_info=True)
        try:
            from apps.common.broadcast import emit_resource_changed

            emit_resource_changed(change.competition_id, 'packages', 'updated',
                                  {'requestId': change.id})
        except Exception:
            logger.debug('规则变更导入广播失败', exc_info=True)
    return result


HANDLERS = {
    BackgroundJob.Kind.SETTLEMENT: _run_settlement,
    BackgroundJob.Kind.FISCAL_OPEN: _run_fiscal_open,
    BackgroundJob.Kind.FISCAL_CLOSE: _run_fiscal_close,
    BackgroundJob.Kind.PACKAGE_IMPORT: _run_package_import,
    BackgroundJob.Kind.PACKAGE_CHANGE_IMPORT: _run_package_change,
}


def run_job(job: BackgroundJob) -> BackgroundJob:
    """执行单个任务：状态、进度、结果、错误全部落库。"""
    from apps.common import context as ctx
    from apps.global_.competitions.models import Competition
    from BusinessCompetitionManagerWeb.settings.databases import register_competition_db

    job.status = BackgroundJob.Status.RUNNING
    job.started_at = timezone.now()
    job.progress = 10
    job.message = '准备执行'
    job.save(update_fields=['status', 'started_at', 'progress', 'message'])

    competition = Competition.objects.using('default').filter(pk=job.competition_id).first()
    if competition is None:
        job.status = BackgroundJob.Status.FAILED
        job.error = '比赛不存在'
        job.finished_at = timezone.now()
        job.save(update_fields=['status', 'error', 'finished_at'])
        return job

    try:
        register_competition_db(competition.db_name)
        ctx.set_competition_context(competition.id, competition.db_name)
        handler = HANDLERS.get(job.kind)
        if handler is None:
            raise JobError(f'未实现的任务类型：{job.kind}')
        result = handler(job)
        job.result = result or {}
        job.status = BackgroundJob.Status.SUCCESS
        job.progress = 100
        job.message = '已完成'
    except Exception as exc:
        job.status = BackgroundJob.Status.FAILED
        job.error = f'{type(exc).__name__}: {exc}'
        job.message = '执行失败'
    finally:
        job.finished_at = timezone.now()
        job.save(update_fields=['status', 'progress', 'message', 'result', 'error',
                                'finished_at'])
        # 后台任务的实际写入发生在 HTTP 请求返回之后：无论成功失败都在结束补一次
        # 资源信号，否则其他页面只会收到入队时的旧信号，等不到导入/结算结果。
        if job.kind == BackgroundJob.Kind.PACKAGE_IMPORT:
            _emit_job_resource(competition.id, 'packages', job.id)
        elif job.kind == BackgroundJob.Kind.SETTLEMENT:
            _emit_job_resource(competition.id, 'settlement', job.id)
        ctx.clear_request_context()
    return job


def _emit_job_resource(competition_id, resource: str, job_id: int) -> None:
    """后台任务写入完成后补发资源变更信号（失败不影响任务结果）。"""
    try:
        from apps.common.broadcast import emit_resource_changed

        emit_resource_changed(
            competition_id, resource, 'updated', {'jobId': job_id})
    except Exception:  # noqa: BLE001 —— 推送失败可由重连重放/页面轮询兜底
        logger.debug(
            '后台任务资源广播失败 resource=%s job=%s',
            resource, job_id, exc_info=True,
        )


def run_pending(*, limit: int = 5) -> list:
    """取一批待执行任务顺序跑（worker 命令调用）。"""
    _recover_stale_running_jobs()
    now = timezone.now()
    with transaction.atomic(using='default'):
        jobs = list(
            BackgroundJob.objects.using('default')
            .select_for_update(skip_locked=True)
            .filter(status=BackgroundJob.Status.PENDING)
            .order_by('id')[:limit]
        )
        for job in jobs:
            job.status = BackgroundJob.Status.RUNNING
            job.started_at = now
            job.progress = 10
            job.message = '准备执行'
            job.save(update_fields=['status', 'started_at', 'progress', 'message'])
    return [run_job(job) for job in jobs]
