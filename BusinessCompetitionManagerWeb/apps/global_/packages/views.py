"""比赛包 API：POST .../package 上传→建库→导入，返回报告。"""

import hashlib
import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from django.core.cache import cache
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import (
    IsSystemOrCompetitionSuperAdmin, IsSystemSuperAdmin, get_membership,
)
from apps.common.tempdirs import temporary_dir
from apps.competition.contracts.services import contract_types_for_competition
from apps.global_.jobs import services as job_services
from apps.global_.competitions.models import Competition
from apps.global_.packages import importer
from apps.global_.packages.models import Package, PackageChangeRequest
from apps.global_.plugins.models import PluginRegistry


def _package_data(p: Package) -> dict:
    return {
        'id': p.id,
        'fileName': p.file_name,
        'sha256': p.sha256,
        'status': p.status,
        'report': p.import_report,
        'createdBy': p.created_by,
        'createdByUsername': p.created_by_username,
        'createdAt': p.created_at.isoformat(),
    }


def _change_request_data(change: PackageChangeRequest) -> dict:
    return {
        'id': change.id,
        'competitionId': change.competition_id,
        'fileName': change.file_name,
        'sha256': change.sha256,
        'status': change.status,
        'requestedBy': change.requested_by,
        'requestedByUsername': change.requested_by_username,
        'reviewedBy': change.reviewed_by,
        'reviewedByUsername': change.reviewed_by_username,
        'reason': change.reason,
        'reviewNote': change.review_note,
        'packageId': change.package_id,
        'report': change.import_report,
        'createdAt': change.created_at.isoformat(),
        'reviewedAt': change.reviewed_at.isoformat() if change.reviewed_at else None,
        'finishedAt': change.finished_at.isoformat() if change.finished_at else None,
    }


class PackageUploadView(APIView):
    """上传比赛包（multipart: file）→ 解析/建库/导入 → 返回导入报告。

    权限：仅系统超级管理员（上传权限严格管控）。
    """

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def post(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        upload = request.FILES.get('file')
        if upload is None:
            return Response({'code': 400, 'message': '缺少上传文件（file）', 'details': ''}, status=400)
        if not upload.name.lower().endswith('.zip'):
            return Response({'code': 400, 'message': '比赛包必须是 .zip 压缩包', 'details': ''}, status=400)

        # 比赛已结束：终局状态，不允许再改规则数据（区域/产业字段、公司初始值等）
        if competition.status == Competition.Status.CLOSED:
            return Response(
                {'code': 409, 'message': '比赛已结束，不允许重新导入比赛包', 'details': ''},
                status=409,
            )

        # 比赛已进入报名/进行/结算：先提交规则变更审批，批准后才在冻结窗口内导入
        active_statuses = {
            Competition.Status.ENROLLING,
            Competition.Status.RUNNING,
            Competition.Status.SETTLING,
        }
        if competition.status in active_statuses:
            if competition.rules_frozen:
                return Response(
                    {'code': 423, 'message': '比赛规则变更正在执行，请稍后重试', 'details': ''},
                    status=423,
                )
            raw = b''.join(upload.chunks())
            stored = default_storage.save(
                f'packages/pending/{uuid.uuid4().hex}.zip', ContentFile(raw))
            change = PackageChangeRequest.objects.create(
                competition=competition,
                file_name=upload.name,
                file_path=stored,
                sha256=hashlib.sha256(raw).hexdigest(),
                requested_by=getattr(request.user, 'id', None),
                requested_by_username=getattr(request.user, 'username', ''),
                reason=str(request.data.get('reason') or '').strip(),
            )
            return Response(
                {'request': _change_request_data(change),
                 'message': '比赛进行中，已提交规则变更审批；批准后自动导入'},
                status=status.HTTP_202_ACCEPTED,
            )

        # 后台导入：先把 zip 落盘，再入队（导入可能建库+迁移，耗时长）
        async_flag = str(request.data.get('async') or '').lower() in ('1', 'true', 'yes')
        if async_flag:
            stored = default_storage.save(
                f'packages/pending/{uuid.uuid4().hex}.zip',
                ContentFile(b''.join(upload.chunks())),
            )
            job = job_services.enqueue(
                kind='PACKAGE_IMPORT', competition_id=competition.id,
                user=request.user,
                payload={'storedPath': stored, 'fileName': upload.name},
                dedupe=False,
            )
            return Response({'job': job_services.serialize(job)}, status=status.HTTP_202_ACCEPTED)

        with temporary_dir('gipfel_upload_') as tmp_dir:
            tmp_path = str(tmp_dir / 'package.zip')
            with open(tmp_path, 'wb') as tmp:
                for chunk in upload.chunks():
                    tmp.write(chunk)
            try:
                package = importer.import_package(
                    competition=competition, zip_path=tmp_path,
                    file_name=upload.name, user=request.user,
                )
            except importer.ImportFailure as exc:
                return Response({
                    'code': 422, 'message': '比赛包导入失败', 'details': exc.report,
                }, status=422)

            return Response(_package_data(package), status=status.HTTP_201_CREATED)


class PackageListView(APIView):
    """比赛包导入历史（含报告）。"""

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def get(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        packages = competition.packages.all()[:20]
        return Response([_package_data(p) for p in packages])


class ContractTypeListView(APIView):
    """导入后自动暴露的合同类型接口（GET .../contract-types，含 schema）。

    可见性与比赛详情一致（系统超级管理员或本比赛成员）——参赛代表创建合同需要 schema。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        if not (request.user.is_superuser or get_membership(request.user, cid)):
            return Response({'code': 403, 'message': '无权查看该比赛', 'details': ''}, status=403)
        return Response(contract_types_for_competition(competition))


class IndustryListView(APIView):
    """本比赛**已导入**的产业插件（组队分配公司时「选择产业」的下拉数据）。

    只列已导入的产业：只有它们能给公司初始化字段值，乱填产业标识会建出没有字段数据的公司。
    可见性与合同类型一致（系统超级管理员或本比赛成员）。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        if not (request.user.is_superuser or get_membership(request.user, cid)):
            return Response({'code': 403, 'message': '无权查看该比赛', 'details': ''}, status=403)
        from apps.global_.packages.models import PackagePlugin

        seen, rows = set(), []
        links = (
            PackagePlugin.objects
            .filter(package__competition=competition, kind='INDUSTRY')
            .select_related('plugin')
            .order_by('-id')
        )
        for link in links:
            if link.key in seen:
                continue
            seen.add(link.key)
            rows.append({
                'key': link.key,
                'name': link.plugin.name or link.key,
                'version': link.version,
            })
        rows.sort(key=lambda r: r['name'])
        return Response(rows)


class PluginRegistryView(APIView):
    """插件管理：已注册的不可变插件版本（仅系统超级管理员）。

    ``?competitionId=<cid>`` 时只返回该比赛导入过的插件（经 PackagePlugin 关联），
    实现「合同/产业插件按比赛隔离」。
    """

    permission_classes = [IsSystemSuperAdmin]

    def get(self, request):
        qs = PluginRegistry.objects.all()

        competition_id = request.query_params.get('competitionId') or request.query_params.get('cid')
        if competition_id:
            try:
                competition_id = int(competition_id)
            except (TypeError, ValueError):
                return Response(
                    {'code': 400, 'message': 'competitionId 非法', 'details': ''}, status=400)
            qs = qs.filter(
                package_links__package__competition_id=competition_id).distinct()

        kind = (request.query_params.get('kind') or '').upper()
        if kind:
            qs = qs.filter(kind=kind)
        cache_key = f'plugins:registry:{competition_id or 0}:{kind}'
        data = cache.get(cache_key)
        if data is None:
            data = [
                {
                    'id': p.id, 'kind': p.kind, 'key': p.key, 'name': p.name,
                    'version': p.version, 'sha256': p.sha256, 'fileName': p.file_name,
                    'numberPrefix': p.number_prefix,
                    'uploadedBy': p.uploaded_by, 'uploadedByUsername': p.uploaded_by_username,
                    'auditTrail': p.audit_trail, 'createdAt': p.created_at.isoformat(),
                }
                for p in qs[:200]
            ]
            cache.set(cache_key, data, 15)
        return Response(data)


class PackageChangeRequestListView(APIView):
    """进行中比赛的规则变更申请列表（仅系统超级管理员）。"""

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def get(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        rows = competition.package_change_requests.all()[:50]
        return Response([_change_request_data(row) for row in rows])


class PackageChangeApproveView(APIView):
    """批准规则变更：进入冻结窗口并入队导入。"""

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def post(self, request, cid, pk):
        with transaction.atomic(using='default'):
            change = (PackageChangeRequest.objects.select_for_update()
                      .filter(pk=pk, competition_id=cid).first())
            if change is None:
                return Response({'code': 404, 'message': '变更申请不存在', 'details': ''}, status=404)
            if change.status != PackageChangeRequest.Status.PENDING:
                return Response(
                    {'code': 409, 'message': '该申请已处理，不能重复审批', 'details': ''}, status=409)
            competition = Competition.objects.select_for_update().get(pk=cid)
            if competition.rules_frozen:
                return Response(
                    {'code': 409, 'message': '已有规则变更正在导入', 'details': ''}, status=409)

            competition.rules_frozen = True
            competition.rules_frozen_at = timezone.now()
            competition.save(update_fields=['rules_frozen', 'rules_frozen_at', 'updated_at'])
            change.status = PackageChangeRequest.Status.APPROVED
            change.reviewed_by = getattr(request.user, 'id', None)
            change.reviewed_by_username = getattr(request.user, 'username', '')
            change.review_note = str(request.data.get('note') or '').strip()
            change.reviewed_at = timezone.now()
            change.save(update_fields=[
                'status', 'reviewed_by', 'reviewed_by_username', 'review_note', 'reviewed_at'])
            job = job_services.enqueue(
                kind='PACKAGE_CHANGE_IMPORT', competition_id=cid, user=request.user,
                payload={
                    'requestId': change.id,
                    'storedPath': change.file_path,
                    'fileName': change.file_name,
                },
            )
        return Response(
            {'request': _change_request_data(change),
             'job': job_services.serialize(job)},
            status=status.HTTP_202_ACCEPTED,
        )


class PackageChangeForceUnfreezeView(APIView):
    """POST .../package-requests/force-unfreeze —— 强制解冻（仅系统超级管理员）。

    worker 停摆/任务积压导致比赛永久 423 时的人工止血出口：解除规则冻结、
    终止卡住的导入任务并广播刷新。
    """

    permission_classes = [IsSystemSuperAdmin]

    def post(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        if not competition.rules_frozen:
            return Response(
                {'code': 409, 'message': '比赛不在规则冻结窗口内', 'details': ''}, status=409)
        result = job_services.force_unfreeze(
            competition.id, operator=request.user,
            reason=str(request.data.get('reason') or '').strip())
        return Response({'ok': True, **result})


class PackageChangeRejectView(APIView):
    """拒绝规则变更：删除暂存包，比赛解除等待。"""

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def post(self, request, cid, pk):
        with transaction.atomic(using='default'):
            change = (PackageChangeRequest.objects.select_for_update()
                      .filter(pk=pk, competition_id=cid).first())
            if change is None:
                return Response({'code': 404, 'message': '变更申请不存在', 'details': ''}, status=404)
            if change.status != PackageChangeRequest.Status.PENDING:
                return Response(
                    {'code': 409, 'message': '该申请已处理，不能重复审批', 'details': ''}, status=409)
            change.status = PackageChangeRequest.Status.REJECTED
            change.reviewed_by = getattr(request.user, 'id', None)
            change.reviewed_by_username = getattr(request.user, 'username', '')
            change.review_note = str(request.data.get('note') or '').strip()
            change.reviewed_at = timezone.now()
            change.finished_at = timezone.now()
            change.save(update_fields=[
                'status', 'reviewed_by', 'reviewed_by_username', 'review_note',
                'reviewed_at', 'finished_at'])
        try:
            default_storage.delete(change.file_path)
        except Exception:
            pass
        return Response({'request': _change_request_data(change)})
