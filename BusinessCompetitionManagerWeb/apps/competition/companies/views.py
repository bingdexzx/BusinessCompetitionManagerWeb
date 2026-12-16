"""公司 API：GET .../companies/{id}/tables/{entity|finance}、字段手工修改。"""

from django.conf import settings

from django.db import IntegrityError, transaction
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common import context as ctx
from apps.common.authority import (
    can_act_for_company, can_manage_competition, can_view_company, user_company_ids,
)
from apps.competition.companies.models import Company
from apps.competition.contracts.engine import ContractError, assert_field_writable
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.industries.models import CompanyFieldValue, IndustryField
from apps.competition.regions.models import Region
from apps.global_.memberships.models import CompetitionMembership


def _company_data(c: Company, team_name: str = '') -> dict:
    return {
        'id': c.id, 'name': c.name, 'industryKey': c.industry_key,
        'teamId': c.team_id, 'teamName': team_name or '',
        'regionId': c.region_id,
        'status': c.status,
        'createdAt': c.created_at.isoformat(),
    }


def _team_names(team_ids) -> dict:
    """队伍 ID → 队伍名（队伍在全局库；只取这些 ID）。"""
    ids = [t for t in team_ids if t]
    if not ids:
        return {}
    from apps.global_.teams.models import Team
    return dict(Team.objects.filter(pk__in=ids).values_list('id', 'name'))


class CompanyListView(APIView):
    """GET 公司列表（超级管理员/管理员/参赛代表各自按其可见范围过滤）。

    ``?assigned=1``：只要已分配公司（组队完成后由分配流程创建，team_id 非空）——
    「公司管理」页用它，保证未分配公司的行不出现。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        ids = user_company_ids(request.user)
        assigned = (request.query_params.get('assigned') or '').lower() in ('1', 'true', 'yes')
        # ?all=1：创建合同时，管理员/超级管理员可选全部公司；
        # 其他角色忽略该参数，仍按可见范围返回（避免前端因 403 显示「无数据」）
        all_requested = (request.query_params.get('all') or '').lower() in ('1', 'true', 'yes')
        if all_requested:
            is_chair = CompetitionMembership.objects.filter(
                user=request.user, competition_id=cid,
                identity=CompetitionMembership.Identity.ADMIN).exists()
            if request.user.is_superuser or is_chair:
                ids = {'*'}

        # 公司列表读多写少：按「可见范围 + assigned」缓存 15s；变更由 companies/teams 广播失效
        from apps.common.cache import remember

        scope = '*' if '*' in ids else tuple(sorted(int(c) for c in ids))
        return Response(remember(
            'company-list', (cid, assigned, scope),
            lambda: _company_list(cid, ids, assigned), timeout=settings.CACHE_TTL_COMPANY_LIST))


def _company_list(cid, ids, assigned: bool) -> list:
    qs = Company.objects.all()
    if assigned:
        qs = qs.filter(team_id__isnull=False)
    if '*' not in ids:
        qs = qs.filter(pk__in=ids or [-1])
    rows = list(qs)
    names = _team_names([c.team_id for c in rows])
    return [_company_data(c, names.get(c.team_id, '')) for c in rows]


def _serialize_table_fields(fields, rows, versions) -> list:
    """字段定义 + 各财年行的值与版本（单公司与批量接口共用同一响应形状）。"""
    return [
        {
            'key': f.field_key, 'name': f.name, 'type': f.field_type,
            'industryKey': f.industry_key,
            'isCalculated': f.is_calculated, 'formula': f.formula,
            'group': (f.meta or {}).get('group', '') if isinstance(f.meta, dict) else '',
            'min': (f.meta or {}).get('min') if isinstance(f.meta, dict) else None,
            'max': (f.meta or {}).get('max') if isinstance(f.meta, dict) else None,
            'values': rows.get(f.field_key, {}),
            'versions': versions.get(f.field_key, {}),
        }
        for f in fields
    ]


def _available_fields(company, all_fields: list, active: list) -> list:
    from apps.competition.industries.services import company_industry_field_map

    available = {
        field.pk for field in company_industry_field_map(company, all_fields).values()
    }
    return [f for f in active if f.pk in available]


class CompanyTableView(APIView):
    """实体信息表 / 财务报表（按字段定义的 dataTable 归属展开）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk, table):
        # 只读：队长与队员都能看本公司；写操作仅管理员（所辖公司）
        if not can_view_company(request.user, pk):
            return Response({'code': 403, 'message': '无权查看该公司', 'details': ''}, status=403)
        company = Company.objects.get(pk=pk)
        from apps.competition.industries.views import active_fields

        data_table = 'FINANCE' if table == 'finance' else 'ENTITY'
        all_fields = list(IndustryField.objects.filter(data_table=data_table).order_by('id'))
        fields = _available_fields(company, all_fields, active_fields(all_fields))
        rows, versions = {}, {}
        for row in CompanyFieldValue.objects.filter(
                company=company, field_key__in=[f.field_key for f in fields]):
            rows.setdefault(row.field_key, {})[row.fiscal_year_id] = row.value
            versions.setdefault(row.field_key, {})[row.fiscal_year_id] = row.version
        return Response({
            'company': _company_data(company),
            'table': table,
            'fields': _serialize_table_fields(fields, rows, versions),
        })


class CompanyTablesBatchView(APIView):
    """GET 批量数据表：一次返回当前用户可见的全部公司的某张表。

    仪表盘等聚合页按公司逐个拉表会形成 N×2 请求风暴（400 公司≈800 请求）；
    该接口用 2 条查询返回同一形状的 ``items``，可见范围与公司列表一致。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, table):
        ids = user_company_ids(request.user)
        qs = Company.objects.all()
        if '*' not in ids:
            qs = qs.filter(pk__in=ids or [-1])
        companies = list(qs.order_by('id'))

        from apps.competition.industries.views import active_fields

        data_table = 'FINANCE' if table == 'finance' else 'ENTITY'
        all_fields = list(IndustryField.objects.filter(data_table=data_table).order_by('id'))
        active = active_fields(all_fields)

        values_by_company: dict = {}
        versions_by_company: dict = {}
        if companies and active:
            for row in CompanyFieldValue.objects.filter(
                    company_id__in=[c.id for c in companies],
                    field_key__in=[f.field_key for f in active]):
                values_by_company.setdefault(row.company_id, {}).setdefault(
                    row.field_key, {})[row.fiscal_year_id] = row.value
                versions_by_company.setdefault(row.company_id, {}).setdefault(
                    row.field_key, {})[row.fiscal_year_id] = row.version

        team_names = _team_names([c.team_id for c in companies])
        items = [
            {
                'company': _company_data(company, team_names.get(company.team_id, '')),
                'table': table,
                'fields': _serialize_table_fields(
                    _available_fields(company, all_fields, active),
                    values_by_company.get(company.id, {}),
                    versions_by_company.get(company.id, {}),
                ),
            }
            for company in companies
        ]
        return Response({'table': table, 'items': items})


def _coerce_field_value(definition, raw):
    """按字段类型校验并转换手工输入；返回 (value, error)。"""
    field_type = (definition.field_type or '').upper()
    meta = definition.meta if isinstance(definition.meta, dict) else {}
    try:
        if field_type == IndustryField.FieldType.NUMBER:
            value = float(raw)
        elif field_type == IndustryField.FieldType.BOOL:
            if isinstance(raw, bool):
                value = raw
            else:
                text = str(raw).strip().lower()
                if text not in ('true', 'false', '1', '0'):
                    return None, '布尔字段只接受 true / false'
                value = text in ('true', '1')
        elif field_type == IndustryField.FieldType.DATE:
            from datetime import date
            value = raw if isinstance(raw, str) else str(raw)
            date.fromisoformat(value)
        elif field_type == IndustryField.FieldType.TEXT:
            value = str(raw)
        elif field_type in (IndustryField.FieldType.DICT, IndustryField.FieldType.LIST):
            import json

            value = raw
            if isinstance(value, str):
                value = json.loads(value)
            if field_type == IndustryField.FieldType.DICT and not isinstance(value, dict):
                return None, '字典字段只接受 JSON 对象'
            if field_type == IndustryField.FieldType.LIST and not isinstance(value, list):
                return None, '列表字段只接受 JSON 数组'
        else:
            value = raw
    except (TypeError, ValueError):
        label = definition.name or definition.field_key
        return None, f'「{label}」的值格式不正确（{field_type}）'

    if field_type == IndustryField.FieldType.NUMBER:
        import math

        if not math.isfinite(value):
            # NaN 会绕过 min/max 比较，inf/nan 落 jsonb 直接 500
            return None, f'「{definition.name or definition.field_key}」的值必须是有限数值'
        for bound, label, flag in ((meta.get('min'), '最小值', False),
                                   (meta.get('max'), '最大值', True)):
            if bound is None:
                continue
            try:
                limit = float(bound)
            except (TypeError, ValueError):
                continue
            if (value > limit) if flag else (value < limit):
                return None, f'{definition.name or definition.field_key} {flag and "超过" or "低于"}{label} {bound}'
    return value, ''


class CompanyFieldUpdateView(APIView):
    """手工修改字段值（source=MANUAL）；被冻结字段拒绝。"""

    permission_classes = [IsAuthenticated]

    def patch(self, request, cid, pk):
        # 手工改字段值：仅系统超级管理员（管理员也不能改）
        if not can_manage_competition(request.user, cid):
            return Response({'code': 403, 'message': '仅超级管理员可修改公司字段值', 'details': ''},
                            status=403)
        if not can_act_for_company(request.user, pk):
            return Response({'code': 403, 'message': '无权修改该公司', 'details': ''}, status=403)
        company = Company.objects.get(pk=pk)
        field_key = request.data.get('fieldKey') or ''
        raw_value = request.data.get('value')
        fiscal_year_id = request.data.get('fiscalYearId')
        expected_version = request.data.get('expectedVersion')
        # 手工修改视为「填值」：空值 / 空白文本一律拒绝（布尔 false 与数值 0 是合法值）
        if raw_value is None or (isinstance(raw_value, str) and not raw_value.strip()):
            return Response({'code': 400, 'message': '字段值必填', 'details': ''}, status=400)

        from apps.competition.industries.services import company_industry_field_map

        definition = company_industry_field_map(
            company, IndustryField.objects.filter(field_key=field_key)
        ).get(field_key)
        if definition is None:
            return Response({'code': 400, 'message': f'字段 {field_key} 未定义',
                             'details': ''}, status=400)
        # 公式字段只由重算写：手工改会被下一次重算覆盖，直接拒绝
        if definition.is_calculated:
            return Response({'code': 400, 'message': '公式计算字段不能手工修改',
                             'details': ''}, status=400)
        value, type_error = _coerce_field_value(definition, raw_value)
        if type_error:
            return Response({'code': 400, 'message': type_error, 'details': ''}, status=400)

        from apps.competition.fiscal.models import FiscalYear
        from apps.competition.fiscal.services import current_open_fiscal_year

        target_year = None
        if fiscal_year_id not in (None, ''):
            try:
                fiscal_year_id = int(fiscal_year_id)
            except (TypeError, ValueError):
                return Response(
                    {'code': 400, 'message': 'fiscalYearId 必须是财年 ID',
                     'details': ''}, status=400)
            target_year = FiscalYear.objects.filter(pk=fiscal_year_id).first()
            if target_year is None:
                return Response(
                    {'code': 400, 'message': '指定财年不存在', 'details': ''}, status=400)
        if definition.data_table == IndustryField.DataTable.FINANCE:
            if target_year is None:
                target_year = current_open_fiscal_year()
                if target_year is None:
                    return Response(
                        {'code': 400, 'message': '财务字段必须指定财年，或先开启财年',
                         'details': ''}, status=400)
        elif target_year is not None:
            return Response(
                {'code': 400, 'message': '实体信息表字段不能指定财年', 'details': ''},
                status=400)

        expected = None
        if expected_version not in (None, ''):
            try:
                expected = int(expected_version)
            except (TypeError, ValueError):
                return Response(
                    {'code': 400, 'message': 'expectedVersion 非法', 'details': ''},
                    status=400)

        try:
            assert_field_writable(company.id, field_key)
        except ContractError as exc:
            return Response({'code': 400, 'message': str(exc), 'details': ''}, status=400)

        alias = ctx.get_competition_alias() or 'default'
        changed_keys = set()
        try:
            with transaction.atomic(using=alias):
                row = CompanyFieldValue.objects.filter(
                    company=company, field_key=field_key,
                    fiscal_year_id=(target_year.pk if target_year else None),
                ).first()
                before = row.value if row is not None else None
                if row is None:
                    # 首次填值：直接建行（并发建行由唯一约束 + 409 兜底）
                    row = CompanyFieldValue.objects.create(
                        company=company, field_key=field_key,
                        fiscal_year=target_year,
                        value=value, version=1,
                    )
                else:
                    if expected is not None and row.version != expected:
                        return Response(
                            {'code': 409, 'message': '该字段已被他人修改，请刷新后重试',
                             'details': ''}, status=409)
                    # 乐观锁 CAS：version 作为条件，被并发改过就 409（而不是静默覆盖）
                    updated = CompanyFieldValue.objects.filter(
                        pk=row.pk, version=row.version,
                    ).update(value=value, version=row.version + 1)
                    if not updated:
                        return Response(
                            {'code': 409, 'message': '该字段已被他人修改，请刷新后重试',
                             'details': ''}, status=409)
                    row.refresh_from_db()
                snapshot = request.META.get('HTTP_X_DEVICE_SCREEN', '')
                FieldLog.objects.create(
                    company=company, field_key=field_key,
                    data_table=definition.data_table if definition else '',
                    event=FieldLog.Event.VALUE_CHANGE, op='SET',
                    before_raw=before, after_raw=value,
                    source=FieldLog.Source.MANUAL,
                    operator_id=request.user.id, operator_username=request.user.username,
                    device_snapshot={'screen': snapshot},
                )
                # 手工改了基础字段 → 立刻重算依赖它的公式字段（不等下一次落账/财年）
                from apps.competition.industries.services import recompute_company_fields

                recompute_company_fields(
                    company,
                    fiscal_year=(
                        target_year if definition.data_table == IndustryField.DataTable.FINANCE
                        else current_open_fiscal_year()
                    ),
                    operator=request.user,
                    log_source=FieldLog.Source.CALC,
                    changed_keys=changed_keys,
                )
                # 财务字段的手工修正同步刷新该财年 CLOSE 快照（含受影响的财务公式）。
                if target_year is not None:
                    from apps.competition.fiscal.models import FiscalYearBackup
                    from apps.competition.fiscal.services import (
                        refresh_field_snapshot_values,
                    )

                    finance_keys = {field_key}
                    if changed_keys:
                        company_defs = company_industry_field_map(
                            company,
                            IndustryField.objects.filter(field_key__in=changed_keys),
                        )
                        finance_keys.update(
                            key for key, field in company_defs.items()
                            if field.data_table == IndustryField.DataTable.FINANCE
                        )
                    refresh_field_snapshot_values(
                        target_year,
                        company_fields={(company.id, key) for key in finance_keys},
                        stage='CLOSE',
                    )
                    backup = FiscalYearBackup.objects.filter(
                        fiscal_year=target_year, company=company).first()
                    if backup is not None:
                        snapshot = dict(backup.snapshot or {})
                        for key in finance_keys:
                            row = CompanyFieldValue.objects.filter(
                                company=company, field_key=key,
                                fiscal_year=target_year).first()
                            if row is not None:
                                snapshot[key] = row.value
                        backup.snapshot = snapshot
                        backup.save(update_fields=['snapshot'])
        except IntegrityError:
            return Response(
                {'code': 409, 'message': '该字段已被他人修改，请刷新后重试',
                 'details': ''}, status=409)
        # 字段值变了要失效 company-list 缓存并让其他端实时刷新（emit 内部会 bump 命名空间）
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(cid, 'companies', 'updated', {'companyId': pk})
        return Response({'fieldKey': field_key, 'value': value, 'version': row.version})


class CompanyIndustryFieldsView(APIView):
    """GET /api/competitions/{cid}/companies/{pk}/industry-fields：该公司可选的产业字段元数据。

    区域总览「添加数据框」的字段下拉用它：按公司所属产业过滤；
    公司没绑产业时返回全部字段。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, pk):
        if not can_view_company(request.user, pk):
            return Response({'code': 403, 'message': '无权查看该公司', 'details': ''}, status=403)
        company = Company.objects.filter(pk=pk).first()
        if company is None:
            return Response({'code': 404, 'message': '公司不存在', 'details': ''}, status=404)

        from apps.competition.industries.views import active_fields
        from apps.competition.industries.services import company_industry_field_map

        qs = IndustryField.objects.all()
        available = {
            field.pk for field in company_industry_field_map(company, qs).values()
        }
        rows = [field for field in active_fields(qs) if field.pk in available]
        return Response([
            {'id': f.id, 'key': f.field_key, 'name': f.name, 'fieldType': f.field_type}
            for f in rows
        ])


class CompanyRegionView(APIView):
    """PATCH /api/competitions/{cid}/companies/{pk}/region：指派 / 调整公司所属区域。

    写权限 = can_manage_competition；``{regionId}`` 为空表示清除区域归属；
    区域不存在返回 400。
    """

    permission_classes = [IsAuthenticated]

    def patch(self, request, cid, pk):
        if not can_manage_competition(request.user, cid):
            return Response({'code': 403, 'message': '无权管理本比赛', 'details': ''}, status=403)
        company = Company.objects.filter(pk=pk).first()
        if company is None:
            return Response({'code': 404, 'message': '公司不存在', 'details': ''}, status=404)

        raw = request.data.get('regionId')
        if raw in (None, ''):
            company.region = None
        else:
            try:
                region_id = int(raw)
            except (TypeError, ValueError):
                return Response({'code': 400, 'message': '区域不存在', 'details': ''}, status=400)
            region = Region.objects.filter(pk=region_id).first()
            if region is None:
                return Response({'code': 400, 'message': '区域不存在', 'details': ''}, status=400)
            company.region = region
        company.save(update_fields=['region'])
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(cid, 'companies', 'updated', {'companyId': pk})
        return Response(_company_data(company))
