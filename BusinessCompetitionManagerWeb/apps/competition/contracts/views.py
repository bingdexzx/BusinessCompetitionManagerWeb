"""合同 API：状态机操作全部委托 contracts.engine，展示组装在 ``presenters``。

本模块只做鉴权、可见性过滤与状态机调用。
"""

from django.conf import settings

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import (
    audit_company_ids, can_manage_competition, user_company_ids,
)
from apps.competition.audit import services as audit_services
from apps.competition.contracts import engine
from apps.competition.contracts.engine import ContractError
from apps.competition.contracts.errors import ContractConflict
from apps.competition.contracts.models import Contract, ContractCheck
from apps.competition.contracts.presenters import _company_map_for, _contract_data
from apps.common.errors import api_error


def _require_capability(request, cid, capability: str):
    """角色权限矩阵守卫：没有该能力返回 403 响应，有则返回 None。"""
    from apps.common.capabilities import has_capability

    if not has_capability(request.user, capability, cid):
        return _error('当前角色没有该权限，请联系超级管理员', 403)
    return None


def _error(message, code=400):
    return api_error(message, code)


def _check_failure_details(exc) -> dict | None:
    """插件检查失败（CheckFailedError）→ 结构化检查结果；其余异常返回 None。

    message 保持引擎原文（兼容既有断言），完整问题清单放 details 供前端展开。
    """
    record = getattr(exc, 'check_record', None)
    if not record:
        return None
    problems = [str(p) for p in record.get('problems') or []]
    checkpoint = record.get('checkpoint') or ''
    contract = record.get('contract')
    return {
        'kind': 'contractCheck',
        'checkpoint': checkpoint,
        'checkpointLabel': dict(ContractCheck.Checkpoint.choices).get(checkpoint, checkpoint),
        'passed': False,
        'count': len(problems),
        'problems': problems,
        'contractId': contract.id if contract is not None else None,
    }


def _contract_error(exc, code=400):
    """ContractError → 统一错误响应；带检查留痕的异常在 details 里附带问题清单。"""
    return api_error(str(exc), 409 if isinstance(exc, ContractConflict) else code,
                     details=_check_failure_details(exc))


def _visible_contracts(request):
    """可见性过滤（DB 侧 JSONB containment + GIN 索引）：不要拉回 Python 过滤 2000+ 合同。"""
    from django.db.models import Q

    ids = user_company_ids(request.user)
    qs = Contract.objects.filter(deleted_at__isnull=True).select_related('fiscal_year')
    if '*' in ids:
        return qs
    q = Q()
    chair = _is_competition_chair(request.user)
    has_scope = False
    managed = audit_company_ids(request.user) if chair else set()
    for company_id in sorted(ids):
        q |= Q(parties__contains=[{'companyId': int(company_id)}])
        if company_id in managed:
            q |= Q(status=Contract.Status.MOD_SIGNING, mod_requests__status='SIGNING',
                   mod_requests__proposed_parties__contains=[{'companyId': int(company_id)}])
        has_scope = True
    if chair:
        # 保留历史发起人的查看权限
        q |= Q(created_by=request.user.id)
        has_scope = True
    if not has_scope:
        return qs.none()
    return qs.filter(q).distinct()


def _visible_contract_or_none(request, pk):
    """按可见性取单个合同（不可见/已删除 → None）：读接口不能裸按 pk 取，调用方按 404 返回。"""
    return _visible_contracts(request).filter(pk=pk).first()


def _is_competition_chair(user) -> bool:
    """当前比赛的管理员。"""
    from apps.common.context import get_competition_id
    from apps.global_.memberships.models import CompetitionMembership

    competition_id = get_competition_id()
    if not (user and user.is_authenticated and competition_id):
        return False
    return CompetitionMembership.objects.filter(
        user=user, competition_id=competition_id, is_active=True,
        identity=CompetitionMembership.Identity.ADMIN,
    ).exists()


class IsContractOperator(BasePermission):
    """合同的写操作（提交/确认/拒绝/终止/修改/补录审核）：仅超管或管理员。"""

    message = '参赛选手只能查看合同'

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and user.is_authenticated
            and (user.is_superuser or _is_competition_chair(user))
        )


class ContractWriteView(APIView):
    """合同写操作基类：参赛选手一律只读。"""

    permission_classes = [IsAuthenticated, IsContractOperator]


def _is_party_actor(user, contract) -> bool:
    """是否为该合同某参与方的**可操作**者（所辖该公司的管理员或超管；参赛代表只读）。"""
    return any(engine.can_represent(user, p.get('companyId')) for p in contract.parties)


class ContractListCreateView(APIView):
    """合同列表（分页/状态筛选）+ 增量同步（``?updatedAfter=<ISO>`` 只拉变更）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        denied = _require_capability(request, cid, 'view.contracts')
        if denied:
            return denied
        contracts = _visible_contracts(request)
        updated_after = request.query_params.get('updatedAfter') or ''
        if updated_after:
            from django.utils.dateparse import parse_datetime

            raw_limit = request.query_params.get('limit')
            if raw_limit and (not raw_limit.isdecimal() or len(raw_limit) > 9 or int(raw_limit) < 1):
                return _error('同步数量必须为正整数')
            try:
                cursor = parse_datetime(updated_after)
            except ValueError:
                cursor = None
            if cursor is None:
                return _error('同步时间格式错误')
            if cursor is not None:
                from django.db.models import Q
                last_id = request.query_params.get('afterId')
                if last_id:
                    if not last_id.isdecimal() or len(last_id) > 18:
                        return _error('同步游标格式错误')
                    contracts = contracts.filter(Q(updated_at__gt=cursor) |
                                                 Q(updated_at=cursor, pk__gt=int(last_id)))
                else:
                    contracts = contracts.filter(updated_at__gt=cursor)
            limit = min(
                int(request.query_params.get('limit', settings.CONTRACT_SYNC_LIMIT)
                    or settings.CONTRACT_SYNC_LIMIT),
                settings.CONTRACT_SYNC_LIMIT_MAX)
            now = timezone.now()
            rows = list(contracts.order_by('updated_at', 'pk')[:limit + 1])
            more = len(rows) > limit
            rows = rows[:limit]
            company_map = _company_map_for(rows)   # 批量解析公司（消 N+1）
            items = [_contract_data(c, thin=True, company_map=company_map) for c in rows]
            return Response({
                'items': items,
                'serverTime': rows[-1].updated_at.isoformat() if more else now.isoformat(),
                'afterId': rows[-1].pk if more else None,
                'hasMore': more,
                'mode': 'delta',
                # 最后一页提供当前可见集合，客户端可据此移除软删除和退出辖区的旧缓存。
                'visibleIds': None if more else list(
                    _visible_contracts(request).order_by('pk').values_list('pk', flat=True)),
            })
        # 全量列表：服务端分页 + 字段裁剪 + 批量公司映射（2000+ 合同）
        for name in ('page', 'pageSize'):
            value = request.query_params.get(name)
            if value and (not value.isdecimal() or len(value) > 9 or int(value) < 1):
                return _error('分页参数必须为正整数')
        page = max(int(request.query_params.get('page', 1) or 1), 1)
        page_size = min(
            int(request.query_params.get('pageSize', settings.CONTRACT_PAGE_SIZE)
                or settings.CONTRACT_PAGE_SIZE),
            settings.CONTRACT_PAGE_SIZE_MAX)
        status_filter = request.query_params.get('status') or ''
        keyword = (request.query_params.get('q') or '').strip()
        if status_filter:
            contracts = contracts.filter(status=status_filter)
        if keyword:
            from django.db.models import Q

            contracts = contracts.filter(
                Q(name__icontains=keyword) | Q(unified_number__icontains=keyword))
        total = contracts.count()
        rows = list(contracts.order_by('-updated_at', '-pk')[(page - 1) * page_size: page * page_size])
        company_map = _company_map_for(rows)
        return Response({
            'items': [_contract_data(c, thin=True, company_map=company_map) for c in rows],
            'total': total,
            'page': page,
            'pageSize': page_size,
        })

    def post(self, request, cid):
        """创建合同草稿前先运行插件检查；补录合同进入超级管理员审核。"""
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        from apps.competition.fiscal.models import FiscalYear

        contract_type_key = (request.data.get('contractTypeKey') or '').strip()
        if not contract_type_key:
            return _error('缺少合同类型 contractTypeKey')
        # 仅系统超级管理员 / 管理员可创建合同，参赛选手只能查看与确认
        if not (request.user.is_superuser or _is_competition_chair(request.user)):
            return _error('仅管理员可创建合同', 403)
        parties = request.data.get('parties') or []
        if not isinstance(parties, list) or not all(
                isinstance(p, dict) and type(p.get('companyId')) is int for p in parties):
            return _error('参与公司格式错误')
        if not request.user.is_superuser and not any(
                engine.can_represent(request.user, p['companyId']) for p in parties):
            return _error('至少一方必须是你所辖的公司', 403)
        from apps.competition.companies.models import Company
        ids = {p['companyId'] for p in parties}
        if Company.objects.filter(pk__in=ids).count() != len(ids):
            return _error('参与公司不存在')

        fiscal_year = None
        fiscal_year_id = request.data.get('fiscalYearId')
        is_backfill = bool(request.data.get('isBackfill'))
        if fiscal_year_id:
            fiscal_year = get_object_or_404(FiscalYear, pk=fiscal_year_id)
        try:
            contract = engine.create_contract(
                contract_type_key=contract_type_key,
                plugin_version=request.data.get('pluginVersion') or '',
                name=request.data.get('name') or '',
                parties=parties,
                inputs=request.data.get('inputs') or {},
                user=request.user,
                is_backfill=is_backfill,
                fiscal_year=fiscal_year,
            )
        except ContractError as exc:
            return _contract_error(exc)
        except ValueError as exc:
            return _error(str(exc))
        audit_services.log_action('CONTRACT_CREATE', actor=request.user,
                                  target=str(contract.id), payload={'type': contract_type_key})
        return Response(_contract_data(contract, viewer=request.user), status=status.HTTP_201_CREATED)


class ContractDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        denied = _require_capability(request, cid, 'view.contracts')
        if denied:
            return denied
        contract = _visible_contract_or_none(request, pk)
        if contract is None:
            return api_error('合同不存在或无权查看', 404)
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))

    def patch(self, request, cid, pk):
        """草稿编辑：拒绝确认退回草稿后，发起方改内容再重新提交。"""
        if not (request.user.is_superuser or _is_competition_chair(request.user)):
            return _error('参赛选手只能查看合同', 403)
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        if not can_manage_competition(request.user, cid):
            contract = Contract.objects.filter(pk=pk, deleted_at__isnull=True).first()
            if contract is None:
                return _error('合同不存在或无权查看', 404)
            if not _is_party_actor(request.user, contract):
                return _error('仅所辖参与方可编辑草稿', 403)
            if 'parties' in request.data and not any(
                    isinstance(p, dict) and type(p.get('companyId')) is int
                    and engine.can_represent(request.user, p['companyId'])
                    for p in (request.data.get('parties') or [])):
                return _error('至少一方必须是你所辖的公司', 403)
        contract = Contract.objects.filter(pk=pk, deleted_at__isnull=True).first()
        if contract is None:
            return _error('合同不存在', 404)
        try:
            engine.update_draft(
                contract, user=request.user, expected_version=request.data.get('actionVersion') or '',
                name=request.data.get('name'),
                parties=request.data.get('parties'),
                inputs=request.data.get('inputs'),
            )
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_DRAFT_UPDATE', actor=request.user,
                                  target=str(contract.id))
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))

    def delete(self, request, cid, pk):
        """仅软删除未落账合同。"""
        if not (request.user.is_superuser or _is_competition_chair(request.user)):
            return _error('参赛选手只能查看合同', 403)
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        if not can_manage_competition(request.user, cid):
            return api_error('仅超级管理员可删除合同', 403)
        contract = Contract.objects.filter(pk=pk, deleted_at__isnull=True).first()
        if contract is None:
            return api_error('合同不存在', 404)

        try:
            contract = engine.delete_contract(contract, user=request.user, expected_version=request.query_params.get('actionVersion') or '')
        except ContractError as exc:
            return _contract_error(exc)

        contract_id = contract.id
        type_key = contract.contract_type_key
        number = contract.unified_number
        audit_services.log_action(
            'CONTRACT_DELETE', actor=request.user, target=str(contract_id),
            payload={'contractTypeKey': type_key, 'unifiedNumber': number})
        return Response({'ok': True, 'id': contract_id})


class ContractPluginDryRunView(APIView):
    """合同插件试跑：用本比赛真实公司字段跑 check/apply，只回显结果、不写库。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid, key):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可试跑插件', 403)
        from apps.competition.contracts.dryrun import dry_run_contract_plugin

        inputs = request.data.get('inputs') if isinstance(request.data.get('inputs'), dict) else None
        company_ids = request.data.get('companyIds')
        if not isinstance(company_ids, list):
            company_ids = None
        try:
            result = dry_run_contract_plugin(
                contract_type_key=key,
                plugin_version=request.data.get('pluginVersion') or '',
                inputs=inputs,
                company_ids=[int(c) for c in company_ids] if company_ids else None,
            )
        except (ValueError, TypeError):
            return _error('试跑参数无效')
        except ContractError as exc:
            return _contract_error(exc)
        return Response(result)


class ContractSubmitView(ContractWriteView):

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk)
        if not _is_party_actor(request.user, contract):
            return _error('只有参与方（所辖管理员）可以提交该合同', 403)
        try:
            engine.submit_contract(contract, user=request.user, expected_version=request.data.get('actionVersion') or '')
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_SUBMIT', actor=request.user, target=str(contract.id))
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractConfirmView(ContractWriteView):
    """T3/T4：按参与方顺序确认；确认链完成自动生成编号并自动执行。"""

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk)
        index = contract.pending_party_index
        parties = sorted(contract.parties, key=lambda p: p.get('confirmOrder', 0))
        if contract.status == Contract.Status.PENDING_PARTY and index < len(parties) and not engine.can_represent(
                request.user, parties[index].get('companyId')):
            return _error('你无权确认当前参与方', 403)
        try:
            engine.confirm_party(contract, user=request.user,
                                 expected_version=request.data.get('actionVersion') or '',
                                 party_role=request.data.get('partyRole'))
        except engine.ContractPermissionError as exc:
            return _error(str(exc), 403)
        except ContractError as exc:
            if contract.status == Contract.Status.EXEC_FAILED and getattr(exc, 'signature_saved', False):
                from apps.common.broadcast import emit_resource_changed
                audit_services.log_action('CONTRACT_CONFIRM', actor=request.user,
                                          target=str(contract.id), payload={'status': contract.status})
                audit_services.log_action('CONTRACT_EXEC_FAILED', actor=request.user,
                                          target=str(contract.id), payload={'reason': str(exc)[:1000]})
                emit_resource_changed(cid, 'contracts', 'updated', {'id': contract.id})
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_CONFIRM', actor=request.user, target=str(contract.id))
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractTerminateView(ContractWriteView):
    """终止合同：参与方可操作者或超级管理员；已落账的先回滚当前轮次。"""

    def get(self, request, cid, pk):
        denied = _require_capability(request, cid, 'view.contracts')
        if denied:
            return denied
        contract = get_object_or_404(_visible_contracts(request), pk=pk)
        try:
            return Response(engine.termination_preview(contract, request.user),
                            headers={'Cache-Control': 'private, no-store'})
        except engine.ContractPermissionError as exc:
            return _error(str(exc), 403)
        except ContractError as exc:
            return _contract_error(exc)

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = Contract.objects.filter(pk=pk, deleted_at__isnull=True).first()
        if contract is None:
            return _error('合同不存在', 404)
        if not (can_manage_competition(request.user, cid)
                or _is_party_actor(request.user, contract)):
            return _error('只有参与方或超级管理员可以终止合同', 403)
        reason = request.data.get('reason') or ''
        try:
            engine.terminate_contract(contract, user=request.user, reason=reason,
                                      impact_version=request.data.get('impactVersion') or '',
                                      confirm_negative=request.data.get('confirmNegative') is True,
                                      expected_version=request.data.get('actionVersion') or '')
        except ContractError as exc:
            return _contract_error(exc)
        action = 'CONTRACT_TERM_REQUEST' if contract.status == Contract.Status.TERM_REVIEW else 'CONTRACT_TERMINATE'
        audit_services.log_action(action, actor=request.user,
                                  target=str(contract.id), payload={'reason': reason})
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractWithdrawView(ContractWriteView):
    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = get_object_or_404(_visible_contracts(request), pk=pk)
        try:
            engine.withdraw_request(contract, user=request.user,
                                    expected_version=request.data.get('actionVersion') or '')
        except engine.ContractPermissionError as exc:
            return _error(str(exc), 403)
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_WITHDRAW', actor=request.user, target=str(pk))
        return Response(_contract_data(contract, viewer=request.user))


class ContractTerminationReviewView(ContractWriteView):
    def post(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可操作', 403)
        contract = get_object_or_404(Contract, pk=pk, deleted_at__isnull=True)
        action = request.data.get('action')
        if action not in ('approve', 'reject'):
            return _error('审核操作必须为 approve 或 reject')
        try:
            engine.review_termination(contract, user=request.user, approve=action == 'approve',
                                      impact_version=request.data.get('impactVersion') or '',
                                      confirm_negative=request.data.get('confirmNegative') is True,
                                      note=request.data.get('note') or '',
                                      expected_version=request.data.get('actionVersion') or '')
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_TERM_REVIEW', actor=request.user,
                                  target=str(pk), payload={'action': action})
        return Response(_contract_data(contract, viewer=request.user))


class ContractRejectView(ContractWriteView):
    """T3'：当前待签方拒签，普通合同退回草稿，修改重签保留原合同。"""

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk)
        try:
            engine.reject_party(contract, user=request.user,
                                expected_version=request.data.get('actionVersion') or '',
                                reason=request.data.get('reason') or '')
        except engine.ContractPermissionError as exc:
            return _error(str(exc), 403)
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_REJECT', actor=request.user,
                                  target=str(contract.id),
                                  payload={'reason': request.data.get('reason') or ''})
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractReturnDraftView(ContractWriteView):
    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk, deleted_at__isnull=True)
        try:
            engine.return_to_draft(contract, user=request.user,
                                   expected_version=request.data.get('actionVersion') or '')
        except engine.ContractPermissionError as exc:
            return _error(str(exc), 403)
        except ContractError as exc:
            return _contract_error(exc)
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractRetryExecuteView(ContractWriteView):

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk, deleted_at__isnull=True)
        if not any(engine.can_represent(request.user, p.get('companyId'))
                   for p in contract.parties):
            return _error('只有参与方可以重试执行', 403)
        try:
            engine.retry_execute(contract, user=request.user, expected_version=request.data.get('actionVersion') or '')
        except ContractError as exc:
            if contract.status == Contract.Status.EXEC_FAILED and not isinstance(exc, ContractConflict):
                audit_services.log_action('CONTRACT_RETRY_FAILED', actor=request.user,
                                          target=str(contract.pk), payload={'reason': str(exc)[:1000]})
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_RETRY_EXECUTE', actor=request.user,
                                  target=str(contract.id))
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractEffectsView(APIView):
    """效果审计：每行带轮次状态与重演值（replayBefore/replayAfter，上游修改后重算）。

    可见范围按 ``audit_company_ids``：参赛代表不可见；管理员按所辖公司过滤；系统超级管理员看全部。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        denied = _require_capability(request, cid, 'view.contracts')
        if denied:
            return denied
        from apps.competition.contracts import ledger

        scope = audit_company_ids(request.user, cid)
        if not scope:
            return api_error('仅超级管理员可操作', 403)
        contract = _visible_contract_or_none(request, pk)
        if contract is None:
            return api_error('合同不存在或无权查看', 404)
        rows = ledger.annotate_effects(contract)
        if '*' not in scope:
            rows = [row for row in rows if row['companyId'] in scope]
        return Response(rows)


class ContractLedgerView(APIView):
    """资金账本链（查账）：(公司, 字段) 全链——初始值 → 各合同节点（当时值+重演值）→ 当前值。

    可见范围按 ``audit_company_ids``：参赛代表不可见；管理员按所辖公司过滤；系统超级管理员看全部。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        denied = _require_capability(request, cid, 'view.contracts')
        if denied:
            return denied
        from apps.competition.contracts import ledger

        scope = audit_company_ids(request.user, cid)
        if not scope:
            return api_error('仅超级管理员可操作', 403)
        contract = _visible_contract_or_none(request, pk)
        if contract is None:
            return api_error('合同不存在或无权查看', 404)
        data = ledger.contract_ledger(contract, None if '*' in scope else scope)
        if '*' not in scope:
            data['chains'] = [c for c in data.get('chains', []) if c['companyId'] in scope]
        return Response(data)


class ContractRequestModifyView(ContractWriteView):

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts_modify')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk)
        if not any(engine.can_represent(request.user, p.get('companyId'))
                   for p in contract.parties):
            return _error('只有参与方可以申请修改', 403)
        try:
            mod = engine.request_modify(contract, user=request.user, expected_version=request.data.get('actionVersion') or '',
                                        reason=request.data.get('reason') or '')
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_MOD_APPLY', actor=request.user,
                                  target=str(contract.id), payload={'reason': mod.reason})
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])),
                        status=status.HTTP_201_CREATED)


class ContractModifyReviewView(ContractWriteView):
    """T7/T7'：超级管理员通过/驳回修改申请。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可操作', 403)
        contract = get_object_or_404(Contract, pk=pk)
        action = request.data.get('action')
        if action not in ('approve', 'reject'):
            return _error('审核操作必须为 approve 或 reject')
        approve = action == 'approve'
        stage = (
            'content' if contract.status == Contract.Status.MOD_REVIEWING else 'request')
        try:
            engine.review_modify(contract, user=request.user, approve=approve,
                                 expected_version=request.data.get('actionVersion') or '',
                                 note=request.data.get('note') or '')
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_MOD_REVIEW', actor=request.user,
                                  target=str(contract.id),
                                  payload={'approve': approve, 'stage': stage})
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractModifySubmitView(ContractWriteView):

    def post(self, request, cid, pk):
        denied = _require_capability(request, cid, 'act.contracts_modify')
        if denied:
            return denied
        contract = get_object_or_404(Contract, pk=pk)
        if not _is_party_actor(request.user, contract):
            return _error('只有参与方（所辖管理员）可以提交修改', 403)
        try:
            engine.submit_changes(contract, user=request.user, expected_version=request.data.get('actionVersion') or '',
                                  inputs=request.data.get('inputs'),
                                  parties=request.data.get('parties'))
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_MOD_SUBMIT', actor=request.user,
                                  target=str(contract.id),
                                  payload={'roundNo': contract.round_no, 'stage': 'content'})
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))


class ContractBackfillReviewView(ContractWriteView):

    def post(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return _error('仅超级管理员可操作', 403)
        contract = get_object_or_404(Contract, pk=pk)
        action = request.data.get('action')
        if action not in ('approve', 'reject'):
            return _error('审核操作必须为 approve 或 reject')
        approve = action == 'approve'
        try:
            engine.review_backfill(contract, user=request.user, approve=approve,
                                   expected_version=request.data.get('actionVersion') or '',
                                   note=request.data.get('note') or '')
        except ContractError as exc:
            return _contract_error(exc)
        audit_services.log_action('CONTRACT_BACKFILL_REVIEW', actor=request.user,
                                  target=str(contract.id), payload={'approve': approve, 'note': request.data.get('note') or ''})
        return Response(_contract_data(contract, with_timeline=True, viewer=request.user,
                                       company_map=_company_map_for([contract])))
