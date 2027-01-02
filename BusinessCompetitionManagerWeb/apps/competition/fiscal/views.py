"""财年 API：开启/结束财年、备份记录。"""

from django.db.models import Count, Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.authority import can_manage_competition, can_read_competition, user_company_ids
from apps.common.capabilities import has_capability
from apps.competition.fiscal import services as fiscal_services
from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYear, FiscalYearBackup
from apps.competition.industries.models import IndustryField
from apps.competition.regions.models import RegionField
from apps.common.errors import api_error


def _require_member(user, cid) -> bool:
    """读权限：本比赛成员（系统超级管理员恒通过）——实现在 apps.common.authority。"""
    return can_read_competition(user, cid)


class FiscalYearListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, cid):
        if not _require_member(request.user, cid):
            return api_error('仅比赛成员可操作', 403)
        years = FiscalYear.objects.all().order_by('year')
        if request.user.is_superuser:
            years = years.annotate(pending_count=Count('contracts', filter=Q(
                contracts__status='PENDING_PARTY', contracts__is_backfill=False,
                contracts__deleted_at__isnull=True)))
        return Response([
            {
                'id': fy.id, 'year': fy.year, 'status': fy.status,
                'statusLabel': fy.get_status_display(),
                'openedAt': fy.opened_at.isoformat(),
                'closedAt': fy.closed_at.isoformat() if fy.closed_at else None,
                'backupCount': fy.backups.count(),
                **({'pendingContractCount': fy.pending_count} if request.user.is_superuser else {}),
            }
            for fy in years
        ])


class FiscalYearOpenView(APIView):
    """开启财年（超级管理员）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return api_error('仅超级管理员可操作', 403)
        try:
            fy = fiscal_services.open_fiscal_year(user=request.user)
        except fiscal_services.FiscalError as exc:
            return api_error(str(exc))
        return Response({'id': fy.id, 'year': fy.year, 'status': fy.status}, status=201)


class FiscalYearCloseView(APIView):
    """结束财年（自动备份各公司字段数据表）。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, cid):
        if not can_manage_competition(request.user, cid):
            return api_error('仅超级管理员可操作', 403)
        try:
            fy = fiscal_services.close_fiscal_year(user=request.user)
        except fiscal_services.FiscalError as exc:
            return api_error(str(exc))
        return Response({'id': fy.id, 'year': fy.year, 'status': fy.status})


class FiscalYearBackupListView(APIView):
    """备份记录（财年末数据表快照）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, fy_id):
        if not _require_member(request.user, cid):
            return api_error('仅比赛成员可操作', 403)
        if not request.user.is_superuser and not has_capability(
                request.user, 'view.companies', cid):
            return api_error('当前角色没有查看公司数据的权限', 403)
        backups = FiscalYearBackup.objects.filter(fiscal_year_id=fy_id).select_related('company')
        company_ids = user_company_ids(request.user, cid)
        if '*' not in company_ids:
            backups = backups.filter(company_id__in=company_ids)
        return Response([
            {
                'id': b.id, 'companyId': b.company_id, 'companyName': b.company.name,
                'snapshot': b.snapshot, 'createdAt': b.created_at.isoformat(),
            }
            for b in backups
        ])


class FiscalFieldSnapshotListView(APIView):
    """财年字段快照查询（仅系统超级管理员）。"""

    permission_classes = [IsAuthenticated]

    def get(self, request, cid, fy_id):
        if not can_manage_competition(request.user, cid):
            return api_error('仅系统超级管理员可查看快照', 403)
        stage = str(request.query_params.get('stage') or '').upper().strip()
        if stage not in FiscalFieldSnapshot.Stage.values:
            return api_error('快照阶段只能是 OPEN 或 CLOSE')
        fy = FiscalYear.objects.filter(pk=fy_id).first()
        if fy is None:
            return api_error('财年不存在', 404)

        from apps.competition.industries.services import company_industry_field_map

        all_company_fields = list(IndustryField.objects.all().order_by('id'))
        company_meta = {}
        for index, field in enumerate(all_company_fields):
            company_meta[field.field_key] = {
                'name': field.name or field.field_key,
                'field_type': field.field_type,
                'data_table': field.data_table,
                'order': (
                    0 if field.data_table == IndustryField.DataTable.ENTITY else 1,
                    index,
                ),
            }
        company_defs_cache = {}
        region_meta = {}
        for index, field in enumerate(RegionField.objects.all().order_by('id')):
            region_meta[field.field_key] = {
                'name': field.name or field.field_key,
                'field_type': field.field_type,
                'order': (0, index),
            }

        snapshots = list(
            FiscalFieldSnapshot.objects
            .filter(fiscal_year_id=fy_id, stage=stage)
            .select_related('company', 'region')
        )
        companies = {}
        regions = {}
        captured_at = None
        for row in snapshots:
            if captured_at is None or row.created_at > captured_at:
                captured_at = row.created_at
            if row.scope == FiscalFieldSnapshot.Scope.COMPANY:
                company = row.company
                if company is None:
                    continue
                group = companies.setdefault(company.id, {
                    'id': company.id, 'name': company.name, 'fields': [],
                })
                if company.id not in company_defs_cache:
                    company_defs_cache[company.id] = company_industry_field_map(
                        company, all_company_fields)
                definition = company_defs_cache[company.id].get(row.field_key)
                if definition is not None:
                    meta = {
                        'name': definition.name or definition.field_key,
                        'field_type': definition.field_type,
                        'data_table': definition.data_table,
                        'order': (
                            0 if definition.data_table == IndustryField.DataTable.ENTITY
                            else 1,
                            definition.id,
                        ),
                    }
                else:
                    meta = company_meta.get(row.field_key, {})
                group['fields'].append({
                    'key': row.field_key,
                    'name': meta.get('name', row.field_key),
                    'fieldType': meta.get('field_type', ''),
                    'dataTable': meta.get('data_table', ''),
                    'value': row.value,
                    '_order': meta.get('order', (2, 0)),
                })
            elif row.scope == FiscalFieldSnapshot.Scope.REGION:
                region = row.region
                if region is None:
                    continue
                group = regions.setdefault(region.id, {
                    'id': region.id, 'name': region.name, 'fields': [],
                })
                meta = region_meta.get(row.field_key, {})
                group['fields'].append({
                    'key': row.field_key,
                    'name': meta.get('name', row.field_key),
                    'fieldType': meta.get('field_type', ''),
                    'dataTable': 'REGION',
                    'value': row.value,
                    '_order': meta.get('order', (2, 0)),
                })

        company_rows = []
        for group in sorted(companies.values(), key=lambda item: item['id']):
            fields = sorted(
                group['fields'], key=lambda item: (item['_order'], item['key']))
            for field in fields:
                field.pop('_order', None)
            company_rows.append({
                'id': group['id'], 'name': group['name'], 'fields': fields,
            })
        region_rows = []
        for group in sorted(regions.values(), key=lambda item: item['id']):
            fields = sorted(
                group['fields'], key=lambda item: (item['_order'], item['key']))
            for field in fields:
                field.pop('_order', None)
            region_rows.append({
                'id': group['id'], 'name': group['name'], 'fields': fields,
            })

        return Response({
            'fiscalYear': {
                'id': fy.id,
                'year': fy.year,
                'status': fy.status,
                'statusLabel': fy.get_status_display(),
            },
            'stage': stage,
            'stageLabel': dict(FiscalFieldSnapshot.Stage.choices).get(stage, stage),
            'capturedAt': captured_at.isoformat() if captured_at else None,
            'companies': company_rows,
            'regions': region_rows,
        })
