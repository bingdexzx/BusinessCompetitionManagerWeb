"""队伍与组队码 API：组队 / 产业志愿 / 管理员调整。

- ``POST .../teams``：队长建队（选产业 + 接受调剂的产业）；
- ``POST .../teams/join``：参赛代表凭**组队码**完成组队；
- ``PATCH .../teams/{id}/industry``：管理员手动调整队伍产业（最终定夺），
  并在比赛库创建/更新公司（一队一公司）与产业字段初始值。
"""

import secrets
import string

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common import context as ctx
from apps.common.permissions import (
    IsSystemOrCompetitionSuperAdmin, get_membership,
)
from apps.global_.competitions.models import Competition
from apps.global_.memberships.models import CompetitionMembership
from apps.global_.teams.models import Team, TeamJoinCode, TeamMember


def _team_data(t: Team, company_name: str = '') -> dict:
    members = list(t.members.select_related('user').order_by('role', 'joined_at'))
    return {
        'id': t.id,
        'competitionId': t.competition_id,
        'name': t.name,
        'captainId': t.captain_id,
        'captainName': t.captain.username,
        'industryChoice': t.industry_choice,
        'industryAdjustAccepted': t.industry_adjust_accepted,
        'industryFinal': t.industry_final,
        'companyId': t.company_id,
        'companyName': company_name or '',
        'members': [
            {'userId': m.user_id, 'username': m.user.username,
             'displayName': m.user.display_name, 'role': m.role}
            for m in members
        ],
        'createdAt': t.created_at.isoformat(),
    }


def _company_name_map(competition, company_ids) -> dict:
    """读取比赛库中这些公司的名称（临时切换比赛上下文，用完**还原**）。

    组队列表要显示已分配的公司名，而公司表在比赛库；切换后必须还原，否则影响同一请求的后续处理。
    """
    ids = [cid for cid in company_ids if cid]
    if not ids:
        return {}
    from apps.competition import provisioning
    from apps.competition.companies.models import Company

    prev_id, prev_alias = ctx.get_competition_id(), ctx.get_competition_alias()
    alias = provisioning.ensure_competition_db(competition.db_name)
    ctx.set_competition_context(competition.id, alias)
    try:
        return {c.id: c.name for c in Company.objects.filter(pk__in=ids)}
    finally:
        if prev_alias:
            ctx.set_competition_context(prev_id, prev_alias)
        else:
            ctx.clear_request_context()


def _industry_available(competition, industry_key: str) -> bool:
    """该产业是否已随比赛包导入（只有导入过的产业才能初始化公司字段值）。"""
    from apps.global_.packages.models import PackagePlugin

    return PackagePlugin.objects.filter(
        package__competition=competition, kind='INDUSTRY', key=industry_key).exists()


def _require_player(request, competition):
    """组队前提：**已进入本比赛**（有效成员身份）。

    没进比赛就不能建队/进队；未加入与被停用分别给明确提示。返回 ``(membership, error)``。
    须在 ``transaction.atomic()`` 内调用：会锁住成员行，串行化同一用户的并发建队/进队请求。
    """
    membership = (
        CompetitionMembership.objects.select_for_update()
        .filter(user=request.user, competition=competition).first()
    )
    if membership is None:
        return None, '请先加入本比赛（激活码 / 管理员添加）后再组队'
    if not membership.is_active:
        return None, '你的参赛身份已被停用，请联系管理员'
    return membership, None


class TeamListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        if not (request.user.is_superuser or get_membership(request.user, cid)):
            return Response({'code': 403, 'message': '无权查看该比赛', 'details': ''}, status=403)
        teams = list(competition.teams.all().prefetch_related('members__user'))
        names = _company_name_map(competition, [t.company_id for t in teams])
        return Response([_team_data(t, names.get(t.company_id, '')) for t in teams])

    def post(self, request, cid):
        """队长建队：录入想要的产业与接受调剂的产业。"""
        competition = get_object_or_404(Competition, pk=cid)
        name = (request.data.get('name') or '').strip()
        if not name:
            return Response({'code': 400, 'message': '队伍名称必填', 'details': ''}, status=400)

        try:
            with transaction.atomic():
                _membership, error = _require_player(request, competition)
                if error is not None:
                    return Response({'code': 403, 'message': error, 'details': ''}, status=403)
                if Team.objects.filter(
                        competition=competition, members__user=request.user).exists():
                    return Response(
                        {'code': 400, 'message': '你已加入其他队伍', 'details': ''}, status=400)
                if Team.objects.filter(competition=competition, name=name).exists():
                    return Response(
                        {'code': 400, 'message': '队伍名称已存在', 'details': ''}, status=400)
                team = Team.objects.create(
                    competition=competition,
                    name=name,
                    captain=request.user,
                    industry_choice=request.data.get('industryChoice') or [],
                    industry_adjust_accepted=request.data.get('industryAdjustAccepted') or [],
                )
                TeamMember.objects.create(
                    team=team, user=request.user, role=TeamMember.Role.CAPTAIN)
        except IntegrityError:
            return Response(
                {'code': 400, 'message': '队伍名称已存在或你已加入其他队伍', 'details': ''},
                status=400)
        return Response(_team_data(team), status=status.HTTP_201_CREATED)


class TeamDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid, tid):
        if not (request.user.is_superuser or get_membership(request.user, cid)):
            return Response({'code': 403, 'message': '无权查看该比赛', 'details': ''}, status=403)
        team = get_object_or_404(Team, pk=tid, competition_id=cid)
        return Response(_team_data(team))


class TeamJoinCodeView(APIView):
    """生成组队码（队长）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid, tid):
        team = get_object_or_404(Team, pk=tid, competition_id=cid)
        if team.captain_id != request.user.id and not request.user.is_superuser:
            return Response({'code': 403, 'message': '只有队长可以生成组队码', 'details': ''}, status=403)
        if not request.user.is_superuser:
            membership = get_membership(request.user, cid)
            if membership is None:
                inactive = CompetitionMembership.objects.filter(
                    user=request.user, competition_id=cid).exists()
                message = (
                    '你的参赛身份已被停用，请联系管理员'
                    if inactive
                    else '请先加入本比赛（激活码 / 管理员添加）后再组队'
                )
                return Response({'code': 403, 'message': message, 'details': ''}, status=403)
        alphabet = string.ascii_uppercase + string.digits
        code = ''.join(secrets.choice(alphabet) for _ in range(8))
        try:
            max_uses = int(request.data.get('maxUses') or 1)
        except (TypeError, ValueError, OverflowError):
            return Response({'code': 400, 'message': '可用次数必须是整数', 'details': ''}, status=400)
        if max_uses < 1:
            return Response({'code': 400, 'message': '可用次数必须大于 0', 'details': ''}, status=400)
        join_code = TeamJoinCode.objects.create(
            team=team,
            code=code,
            expires_at=timezone.now() + timezone.timedelta(days=7),
            max_uses=max_uses,
            created_by=request.user.id,
        )
        return Response({
            'id': join_code.id, 'code': join_code.code,
            'expiresAt': join_code.expires_at.isoformat(),
            'maxUses': join_code.max_uses, 'usedCount': join_code.used_count,
        }, status=status.HTTP_201_CREATED)


class TeamJoinView(APIView):
    """参赛代表凭组队码完成组队。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        competition = get_object_or_404(Competition, pk=cid)
        code = (request.data.get('code') or '').strip()
        try:
            with transaction.atomic():
                _membership, error = _require_player(request, competition)
                if error is not None:
                    return Response(
                        {'code': 403, 'message': error, 'details': ''}, status=403)
                join_code = (
                    TeamJoinCode.objects.select_for_update()
                    .select_related('team')
                    .filter(code=code)
                    .first()
                )
                if (join_code is None or join_code.team.competition_id != cid
                        or not join_code.is_valid):
                    return Response(
                        {'code': 400, 'message': '组队码无效或已过期', 'details': ''},
                        status=400)
                if Team.objects.filter(
                        competition=competition, members__user=request.user).exists():
                    return Response(
                        {'code': 400, 'message': '你已加入其他队伍', 'details': ''}, status=400)

                team = join_code.team
                TeamMember.objects.create(
                    team=team, user=request.user, role=TeamMember.Role.MEMBER)
                join_code.used_count += 1
                join_code.save(update_fields=['used_count'])
        except IntegrityError:
            return Response(
                {'code': 400, 'message': '你已加入该队伍', 'details': ''}, status=400)
        return Response(_team_data(team), status=status.HTTP_201_CREATED)


class TeamIndustryAdjustView(APIView):
    """管理员手动调整队伍产业（最终产业分配由管理员定夺）。

    同时在比赛库创建/更新公司（一队一公司）并按产业插件回填初始字段值。
    """

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def patch(self, request, cid, tid):
        team = get_object_or_404(Team, pk=tid, competition_id=cid)
        industry_final = (request.data.get('industryFinal') or '').strip()
        if industry_final and not _industry_available(team.competition, industry_final):
            return Response({
                'code': 400,
                'message': f'产业「{industry_final}」尚未在本比赛导入（请先在比赛包中导入该产业插件）',
                'details': '',
            }, status=400)
        team.industry_final = industry_final
        if 'industryChoice' in request.data:
            team.industry_choice = request.data.get('industryChoice') or []
        if 'industryAdjustAccepted' in request.data:
            team.industry_adjust_accepted = request.data.get('industryAdjustAccepted') or []
        team.save()

        if industry_final:
            _sync_team_company(team, request.user)
        return Response(_team_data(team))


class TeamCompanyAssignView(APIView):
    """分配/修改队伍公司（仅系统超级管理员）。

    管理员**选择产业 + 填写公司名称**为队伍分配公司：
    - 在比赛库创建/更新对应公司（一队一公司），按产业插件回填初始字段值；
    - 分配后公司由**所辖管理员**管理（可操作股票与合同），参赛代表只读
      （apps.common.authority：user_company_ids 可查看；写操作另需能力开关与所辖范围）。
    """

    permission_classes = [IsSystemOrCompetitionSuperAdmin]

    def post(self, request, cid, tid):
        team = get_object_or_404(Team, pk=tid, competition_id=cid)
        industry_key = (request.data.get('industryKey')
                        or request.data.get('industryFinal') or '').strip()
        company_name = (request.data.get('companyName') or '').strip()

        if not industry_key:
            return Response({'code': 400, 'message': '请选择产业', 'details': ''}, status=400)
        if not company_name:
            return Response({'code': 400, 'message': '请输入公司名称', 'details': ''}, status=400)
        if len(company_name) > 120:
            return Response(
                {'code': 400, 'message': '公司名称最长 120 个字符', 'details': ''}, status=400)
        if not _industry_available(team.competition, industry_key):
            return Response({
                'code': 400,
                'message': f'产业「{industry_key}」尚未在本比赛导入（请先在比赛包中导入该产业插件）',
                'details': '',
            }, status=400)

        team.industry_final = industry_key
        team.save(update_fields=['industry_final', 'updated_at'])
        company = _sync_team_company(team, request.user, company_name=company_name)
        return Response(_team_data(team, company.name))


def _sync_team_company(team: Team, operator, company_name: str = ''):
    """锁队伍行后同步公司：避免并发分配给同一队伍建出两家公司。"""
    from django.db import transaction

    with transaction.atomic():
        locked = Team.objects.select_for_update().get(pk=team.pk)
        company = _sync_team_company_locked(locked, operator, company_name=company_name)
        # 调用方可能继续用原对象拼响应：把锁定行上的结果同步回去
        team.company_id = company.id
        team.industry_final = locked.industry_final
        return company


def _sync_team_company_locked(team: Team, operator, company_name: str = ''):
    """队伍 → 公司（比赛库）：创建/更新公司并初始化产业字段值。

    ``company_name`` 为空时退回队伍名（兼容「调整产业」入口）。
    """
    from apps.competition import provisioning
    from apps.competition.companies.models import Company
    from apps.competition.fiscal.services import current_open_fiscal_year
    from apps.competition.industries import services as industry_services

    competition = team.competition
    name = (company_name or '').strip() or team.name
    alias = provisioning.ensure_competition_db(competition.db_name)
    previous_id = ctx.get_competition_id()
    previous_alias = ctx.get_competition_alias()
    ctx.set_competition_context(competition.id, alias)
    fiscal_year = current_open_fiscal_year()
    try:
        if team.company_id:
            company = Company.objects.filter(pk=team.company_id).first()
        else:
            company = None
        if company is None:
            company = Company.objects.create(
                name=name, industry_key=team.industry_final, team_id=team.id,
            )
            initial = industry_services.industry_initial_values(competition, team.industry_final)
            industry_services.initialize_company_values(
                company, initial, fiscal_year=fiscal_year)
            industry_services.recompute_company_fields(
                company, fiscal_year=fiscal_year, log_source='CALC')
        else:
            old_key = company.industry_key
            company.name = name
            company.industry_key = team.industry_final
            company.team_id = team.id
            company.save()
            if old_key != team.industry_final:
                initial = industry_services.industry_initial_values(competition, team.industry_final)
                industry_services.initialize_company_values(
                    company, initial, fiscal_year=fiscal_year)
                industry_services.recompute_company_fields(
                    company, fiscal_year=fiscal_year, log_source='CALC')
        team.company_id = company.id
        team.save(update_fields=['company_id'])
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'companies', 'updated',
            {'reason': 'team-sync'})
    finally:
        # 恢复请求原有的比赛上下文（而非清空整个请求上下文，
        # 否则同请求的网络日志丢失归属、后续比赛域访问直接 500）
        if previous_alias:
            ctx.set_competition_context(previous_id, previous_alias)
        else:
            ctx.clear_competition_context()
    return company
