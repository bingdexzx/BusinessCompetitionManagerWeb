"""财年编排。

- 开启财年：创建 FiscalYear(OPEN)，触发产业字段与区域字段的**财年定时器**（FY_START）；
- 财年开始：定时器执行后生成公司字段、区域字段的 OPEN 快照；
- 结束财年：先执行 FY_END 定时器 → **自动备份一次各公司字段数据表** → 生成字段 CLOSE 快照
  → FiscalYear(CLOSED)；
- 补录修改历史字段后，按目标财年重算公式字段，并刷新所补录财年 CLOSE 快照中的受影响字段；
- 补录：以所补录财年末备份快照为执行基准（engine._backup_basis）。
"""

import copy
import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.common import context as ctx
from apps.competition.companies.models import Company
from apps.competition.fieldlogs.models import FieldLog
from apps.competition.fiscal.models import FiscalFieldSnapshot, FiscalYear, FiscalYearBackup
from apps.competition.industries.models import CompanyFieldValue, IndustryField

logger = logging.getLogger(__name__)


class FiscalError(Exception):
    pass


def comp_atomic():
    """比赛库事务（多库架构下事务必须落在比赛库连接上）。"""
    return transaction.atomic(using=(ctx.get_competition_alias() or 'default'))


def _assert_no_contract_modification():
    """合同修改冻结期间禁止开/关财年，避免定时器写入冻结公司的资源。"""
    from apps.competition.contracts import engine as contract_engine
    from apps.competition.ledger.models import ContractFreeze

    contract_engine.expire_stale_freezes()
    freeze = (
        ContractFreeze.objects
        .filter(field_key=contract_engine.ALL_FIELDS, unfrozen_at__isnull=True)
        .select_related('contract')
        .first()
    )
    if freeze is not None:
        label = freeze.contract.unified_number or freeze.contract.id
        raise FiscalError(
            f'合同 {label} 正在修改，公司资源冻结中，暂不能开启或结束财年')


def notify_field_snapshots_changed():
    """提示当前比赛的字段快照发生变化，供快照管理页实时重拉。"""
    competition_id = ctx.get_competition_id()
    if not competition_id:
        return
    from apps.common.broadcast import emit_resource_changed

    transaction.on_commit(
        lambda: emit_resource_changed(
            competition_id, 'fiscal-snapshots', 'updated', {}),
        using=(ctx.get_competition_alias() or 'default'),
    )


def notify_fiscal_year_changed():
    """提示当前比赛的财年状态/字段发生变化，供公司页与财年详情实时重拉。"""
    competition_id = ctx.get_competition_id()
    if not competition_id:
        return
    from apps.common.broadcast import emit_resource_changed

    transaction.on_commit(
        lambda: emit_resource_changed(
            competition_id, 'fiscal-years', 'updated', {}),
        using=(ctx.get_competition_alias() or 'default'),
    )


def current_open_fiscal_year():
    """当前进行中的财年（没有则返回 None），供“此刻发生”的公式重算确定财务字段落点。"""
    return FiscalYear.objects.filter(status=FiscalYear.Status.OPEN).order_by('-year').first()


def _lock_fiscal_transition():
    """每场比赛独立数据库。事务锁在首个财年尚无可锁行时也能排斥其他开关请求。"""
    connection = transaction.get_connection(ctx.get_competition_alias() or 'default')
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(hashtext('gipfel.fiscal.transition'), 0)")
        if not cursor.fetchone()[0]:
            raise FiscalError('正在开启或结束财年，请刷新后重试')
    # 保留与其他持有财年行锁的业务操作之间的互斥。
    list(FiscalYear.objects.select_for_update().order_by('id'))


def open_fiscal_year(*, user) -> FiscalYear:
    """开启财年（超级管理员）：触发 FY_START 财年定时器字段并生成 OPEN 字段快照。"""
    with comp_atomic():
        _lock_fiscal_transition()
        if FiscalYear.objects.filter(status=FiscalYear.Status.OPEN).exists():
            raise FiscalError('已有进行中的财年')
        last = FiscalYear.objects.order_by('-year').first()
        _assert_no_contract_modification()
        # 财年从 0 开始：首个财年 year=0，之后 1、2…
        fy = FiscalYear.objects.create(year=(last.year + 1) if last else 0)
        if last is None:
            # 首个财年开启前建档/分配公司的财务初始值只能暂存在无财年行，
            # 这里迁入 FY0，否则财务报表和快照永远看不到这些初始值。
            _seed_first_year_finance_values(fy)
        from apps.competition.regions.services import seed_region_values_for_fiscal_year

        seed_region_values_for_fiscal_year(fy, previous_fy=last)
        _run_timers(fy, trigger=IndustryField.TimerTrigger.FY_START, user=user)
        _snapshot_all_fields(fy, stage=FiscalFieldSnapshot.Stage.OPEN)
        notify_field_snapshots_changed()
        notify_fiscal_year_changed()
    _notify_fiscal_event(fy, event='FY_START')
    return fy


def close_fiscal_year(*, user) -> FiscalYear:
    """结束财年：执行 FY_END 定时器、公司字段备份和 CLOSE 字段快照。"""
    with comp_atomic():
        _lock_fiscal_transition()
        fy = FiscalYear.objects.filter(status=FiscalYear.Status.OPEN).first()
        if fy is None:
            raise FiscalError('没有进行中的财年')
        _assert_no_contract_modification()
        _run_timers(fy, trigger=IndustryField.TimerTrigger.FY_END, user=user)
        _backup_all(fy)
        _snapshot_all_fields(fy, stage=FiscalFieldSnapshot.Stage.CLOSE)
        notify_field_snapshots_changed()
        notify_fiscal_year_changed()
        fy.status = FiscalYear.Status.CLOSED
        fy.closed_at = timezone.now()
        fy.save(update_fields=['status', 'closed_at'])
    _notify_fiscal_event(fy, event='FY_END')
    return fy


FISCAL_NOTICE = {
    'FY_START': ('财年 {year} 开始', '第 {year} 财年已开启，请查看最新财年数据并安排本财年经营。'),
    'FY_END': ('财年 {year} 结束', '第 {year} 财年已结束，系统已自动备份各公司数据表快照。'),
}


def _notify_fiscal_event(fy: FiscalYear, *, event: str):
    """财年开始/结束通知比赛内全部有效成员；通知失败不影响财年操作。"""
    from apps.competition.messages.services import notify_competition_members

    title, body = FISCAL_NOTICE[event]
    competition_id = ctx.get_competition_id()
    payload = {'fiscalYearId': fy.id, 'year': fy.year, 'event': event}
    if competition_id:
        payload['link'] = f'/competitions/{competition_id}/dashboard'
    try:
        notify_competition_members(
            kind=event,
            title=title.format(year=fy.year),
            body=body.format(year=fy.year),
            payload=payload,
        )
    except Exception:  # noqa: BLE001 - 通知失败不能影响财年操作
        logger.exception('财年通知发送失败 fy=%s event=%s', fy.pk, event)


def _backup_all(fy: FiscalYear):
    """财年末备份：财务字段按「精确财年行 → 最新≤当年财年行 → 无财年行」取值，
    与 _snapshot_all_fields 同口径——非定时器财务字段可能只在没有显式写的往年财年有行，
    只看当年行会把这类字段备份成缺失（补录基准按 0 计算）。"""
    for company in Company.objects.all():
        exact = {}
        latest = {}
        legacy = {}
        latest_years = {}
        for row in CompanyFieldValue.objects.filter(company=company):
            key = row.field_key
            if row.fiscal_year_id is None:
                legacy.setdefault(key, row.value)
                continue
            if row.fiscal_year_id == fy.id:
                exact[key] = row.value
            if row.fiscal_year.year <= fy.year:
                previous = latest_years.get(key)
                if previous is None or row.fiscal_year.year > previous:
                    latest_years[key] = row.fiscal_year.year
                    latest[key] = row.value
        snapshot = dict(legacy)
        for key, value in latest.items():
            snapshot.setdefault(key, value)
        snapshot.update(exact)
        FiscalYearBackup.objects.update_or_create(
            fiscal_year=fy, company=company, defaults={'snapshot': snapshot},
        )


def _snapshot_all_fields(fy: FiscalYear, *, stage: str) -> int:
    """生成财年字段快照（公司字段 + 区域字段）。

    每条记录对应一个主体（公司或区域）的一个字段，阶段为 OPEN/CLOSE。
    所有已定义的字段都会落一条记录；还没有显式值的字段使用字段默认值/类型零值，
    方便后续按财年直接读取某个字段，而不必先判断“字段是否曾有值”。
    """
    from apps.competition.regions.models import Region, RegionField, RegionFieldValue
    from apps.competition.industries.services import company_industry_field_map

    stage = str(stage or '').upper()
    if stage not in FiscalFieldSnapshot.Stage.values:
        raise FiscalError(f'不支持的字段快照阶段：{stage}')

    all_company_fields = list(IndustryField.objects.all().order_by('id'))
    region_fields = list(RegionField.objects.all().order_by('id'))
    current_year = fy.year

    # 删除同财年同阶段的旧快照，保证重复生成幂等。
    FiscalFieldSnapshot.objects.filter(fiscal_year=fy, stage=stage).delete()

    rows_by_company = {}
    for row in (CompanyFieldValue.objects
                .select_related('fiscal_year')
                .order_by('company_id', 'id')):
        rows_by_company.setdefault(row.company_id, []).append(row)

    snapshots = []
    for company in Company.objects.all().order_by('id'):
        company_fields = list(
            company_industry_field_map(company, all_company_fields).values())
        entity_values = {}
        current_values = {}
        latest_values = {}
        latest_years = {}
        for row in rows_by_company.get(company.id, ()):
            key = row.field_key
            if row.fiscal_year_id is None:
                # 实体信息表字段没有财年；历史数据中每个字段只有一条。
                entity_values[key] = row.value
                continue
            if row.fiscal_year_id == fy.id:
                current_values[key] = row.value
            year = row.fiscal_year.year
            if year <= current_year:
                previous = latest_years.get(key)
                if previous is None or year > previous:
                    latest_years[key] = year
                    latest_values[key] = row.value

        defined_keys = set()
        for field in company_fields:
            key = field.field_key
            defined_keys.add(key)
            if field.data_table == IndustryField.DataTable.FINANCE:
                if key in current_values:
                    value = current_values[key]
                elif key in latest_values:
                    value = latest_values[key]
                else:
                    value = _timer_default(field)
            else:
                value = entity_values[key] if key in entity_values else _timer_default(field)
            snapshots.append(FiscalFieldSnapshot(
                fiscal_year=fy, stage=stage, scope=FiscalFieldSnapshot.Scope.COMPANY,
                company=company, field_key=key, value=copy.deepcopy(value),
            ))

        # 字段定义被删除/改名后仍保留的历史字段值。
        for key in (set(entity_values) | set(current_values) | set(latest_values)) - defined_keys:
            if key in current_values:
                value = current_values[key]
            elif key in latest_values:
                value = latest_values[key]
            else:
                value = entity_values[key]
            snapshots.append(FiscalFieldSnapshot(
                fiscal_year=fy, stage=stage, scope=FiscalFieldSnapshot.Scope.COMPANY,
                company=company, field_key=key, value=copy.deepcopy(value),
            ))

    region_values_by_region = {}
    region_legacy_by_region = {}
    for row in (RegionFieldValue.objects
                .filter(Q(fiscal_year=fy) | Q(fiscal_year__isnull=True))
                .order_by('region_id', 'id')):
        if row.fiscal_year_id == fy.id:
            region_values_by_region.setdefault(
                row.region_id, {})[row.field_key] = row.value
        else:
            region_legacy_by_region.setdefault(
                row.region_id, {})[row.field_key] = row.value

    for region in Region.objects.all().order_by('id'):
        values = dict(region_legacy_by_region.get(region.id, {}))
        values.update(region_values_by_region.get(region.id, {}))
        defined_keys = set()
        for field in region_fields:
            key = field.field_key
            defined_keys.add(key)
            value = values[key] if key in values else _timer_default(field)
            snapshots.append(FiscalFieldSnapshot(
                fiscal_year=fy, stage=stage, scope=FiscalFieldSnapshot.Scope.REGION,
                region=region, field_key=key, value=copy.deepcopy(value),
            ))
        for key in set(values) - defined_keys:
            snapshots.append(FiscalFieldSnapshot(
                fiscal_year=fy, stage=stage, scope=FiscalFieldSnapshot.Scope.REGION,
                region=region, field_key=key, value=copy.deepcopy(values[key]),
            ))

    if snapshots:
        FiscalFieldSnapshot.objects.bulk_create(snapshots, batch_size=1000)
    return len(snapshots)


def refresh_field_snapshot_values(
        fy: FiscalYear, *, company_fields=(), region_fields=(),
        stage: str = FiscalFieldSnapshot.Stage.CLOSE,
        data_table_overrides=None) -> int:
    """刷新指定财年快照中受影响字段的值（补录执行/修改/回滚时调用）。

    只更新已有的快照行，不重建整份快照：补录只对历史账做局部修正，未受影响的字段
    保持原快照值，避免把当时的历史值改写成当前值。
    """
    from apps.competition.regions.models import RegionField, RegionFieldValue

    stage = str(stage or '').upper()
    if stage not in FiscalFieldSnapshot.Stage.values:
        raise FiscalError(f'不支持的字段快照阶段：{stage}')
    company_fields = {
        (int(company_id), str(field_key))
        for company_id, field_key in company_fields
    }
    region_fields = {
        (int(region_id), str(field_key))
        for region_id, field_key in region_fields
    }
    overrides = {
        (int(company_id), str(field_key)): str(data_table)
        for (company_id, field_key), data_table
        in (data_table_overrides or {}).items()
    }
    if not company_fields and not region_fields:
        return 0

    def _company_snapshot(company_ids, field_keys):
        return {
            (row.company_id, row.field_key): row
            for row in FiscalFieldSnapshot.objects.filter(
                fiscal_year=fy, stage=stage,
                scope=FiscalFieldSnapshot.Scope.COMPANY,
                company_id__in=company_ids, field_key__in=field_keys,
            )
        }

    def _region_snapshot(region_ids, field_keys):
        return {
            (row.region_id, row.field_key): row
            for row in FiscalFieldSnapshot.objects.filter(
                fiscal_year=fy, stage=stage,
                scope=FiscalFieldSnapshot.Scope.REGION,
                region_id__in=region_ids, field_key__in=field_keys,
            )
        }

    changed = []
    if company_fields:
        company_ids = {company_id for company_id, _ in company_fields}
        field_keys = {field_key for _, field_key in company_fields}
        snapshots = _company_snapshot(company_ids, field_keys)
        from apps.competition.industries.services import company_industry_field_map

        companies_by_id = Company.objects.in_bulk(company_ids)
        all_fields = list(IndustryField.objects.all())
        definitions_by_company = {
            company_id: company_industry_field_map(company, all_fields)
            for company_id, company in companies_by_id.items()
        }
        current_values = {}
        entity_values = {}
        latest_values = {}
        rows = (CompanyFieldValue.objects
                .filter(company_id__in=company_ids, field_key__in=field_keys)
                .select_related('fiscal_year'))
        for row in rows:
            key = (row.company_id, row.field_key)
            if row.fiscal_year_id is None:
                entity_values[key] = row.value
                continue
            if row.fiscal_year_id == fy.id:
                current_values[key] = row.value
            year = row.fiscal_year.year
            if year <= fy.year:
                previous = latest_values.get(key)
                if previous is None or year > previous[0]:
                    latest_values[key] = (year, row.value)
        for key in company_fields:
            snapshot = snapshots.get(key)
            if snapshot is None:
                continue
            definition = definitions_by_company.get(key[0], {}).get(key[1])
            data_table = overrides.get(key) or (
                definition.data_table if definition is not None else None)
            if data_table == IndustryField.DataTable.FINANCE:
                if key in current_values:
                    value = current_values[key]
                elif key in latest_values:
                    value = latest_values[key][1]
                elif definition is not None:
                    value = _timer_default(definition)
                else:
                    continue
            elif data_table == IndustryField.DataTable.ENTITY:
                if key in entity_values:
                    value = entity_values[key]
                elif definition is not None:
                    value = _timer_default(definition)
                else:
                    continue
            elif key in current_values:
                value = current_values[key]
            elif key in latest_values:
                value = latest_values[key][1]
            elif key in entity_values:
                value = entity_values[key]
            else:
                continue
            if snapshot.value != value:
                snapshot.value = copy.deepcopy(value)
                changed.append(snapshot)

    if region_fields:
        region_ids = {region_id for region_id, _ in region_fields}
        field_keys = {field_key for _, field_key in region_fields}
        snapshots = _region_snapshot(region_ids, field_keys)
        definitions = {
            field.field_key: field
            for field in RegionField.objects.filter(field_key__in=field_keys)
        }
        target_values = {}
        legacy_values = {}
        for row in RegionFieldValue.objects.filter(
                region_id__in=region_ids, field_key__in=field_keys,
        ).filter(Q(fiscal_year=fy) | Q(fiscal_year__isnull=True)):
            if row.fiscal_year_id == fy.id:
                target_values[(row.region_id, row.field_key)] = row.value
            else:
                legacy_values[(row.region_id, row.field_key)] = row.value
        for key in region_fields:
            snapshot = snapshots.get(key)
            if snapshot is None:
                continue
            definition = definitions.get(key[1])
            if key in target_values:
                value = target_values[key]
            elif key in legacy_values:
                value = legacy_values[key]
            elif definition is not None:
                value = _timer_default(definition)
            else:
                continue
            if snapshot.value != value:
                snapshot.value = copy.deepcopy(value)
                changed.append(snapshot)

    if changed:
        FiscalFieldSnapshot.objects.bulk_update(changed, ['value'])
        notify_field_snapshots_changed()
    return len(changed)


def refresh_fiscal_year_backup_values(fy: FiscalYear, *, company_fields=()) -> int:
    """刷新已存在的财年末备份中受影响公司字段（合同回滚/修正后保持基准一致）。"""
    by_company = {}
    for company_id, field_key in company_fields:
        by_company.setdefault(int(company_id), set()).add(str(field_key))
    if not by_company:
        return 0
    updated = 0
    for company_id, keys in by_company.items():
        backup = FiscalYearBackup.objects.filter(
            fiscal_year=fy, company_id=company_id).first()
        if backup is None:
            continue
        snapshot = dict(backup.snapshot or {})
        target_values = {}
        legacy_values = {}
        for row in CompanyFieldValue.objects.filter(
                company_id=company_id, field_key__in=keys,
        ).filter(Q(fiscal_year=fy) | Q(fiscal_year__isnull=True)):
            if row.fiscal_year_id == fy.id:
                target_values[row.field_key] = row.value
            else:
                legacy_values.setdefault(row.field_key, row.value)
        for key in keys:
            if key in target_values:
                snapshot[key] = target_values[key]
            elif key in legacy_values:
                snapshot[key] = legacy_values[key]
            else:
                snapshot.pop(key, None)
        if snapshot != (backup.snapshot or {}):
            backup.snapshot = snapshot
            backup.save(update_fields=['snapshot'])
            updated += 1
    return updated


def _run_timers(fy: FiscalYear, *, trigger, user):
    """按字段的 timerOp 与 timerValue/timerValueField 在财年开始/结束时设置或增减字段值。"""
    from apps.competition.industries.services import (
        company_industry_field_map, recompute_company_fields,
        timer_field_problem)
    from apps.competition.fieldlogs.models import FieldChange
    from apps.competition.fieldlogs.services import record_field_change
    from plugins_runtime import ops

    all_fields = list(IndustryField.objects.all().order_by('id'))
    any_company_touched = False
    for company in Company.objects.all():
        company_fields = company_industry_field_map(company, all_fields)
        field_types = {
            key: field.field_type for key, field in company_fields.items()
        }
        fields = [
            field for field in company_fields.values()
            if field.timer_enabled and field.timer_trigger == trigger
            and not timer_field_problem(field, field_types=field_types)
        ]
        if not fields:
            continue
        source_fields = {}
        for field in fields:
            source_key = str(field.timer_value_field or '').strip()
            source_field = company_fields.get(source_key) if source_key else None
            if source_field is not None:
                source_fields[source_key] = source_field
        snapshot = {}
        for field in fields:
            snapshot[field.field_key] = _timer_base_value(
                company, field, fy, trigger)
        for source_key, source_field in source_fields.items():
            if source_key not in snapshot:
                snapshot[source_key] = _timer_base_value(
                    company, source_field, fy, trigger)
        touched = False
        for field in fields:
            target_fy = (fy if field.data_table == IndustryField.DataTable.FINANCE
                         else None)
            before = snapshot[field.field_key]
            op = str(field.timer_op or '').upper()
            source_key = str(field.timer_value_field or '').strip()
            timer_value = snapshot[source_key] if source_key else field.timer_value
            try:
                after = (copy.deepcopy(timer_value) if op == 'SET'
                         else ops.apply(before, op, copy.deepcopy(timer_value)))
            except Exception:  # noqa: BLE001 - 非法配置已在导入时提示，运行时跳过
                continue
            row = CompanyFieldValue.objects.filter(
                company=company, field_key=field.field_key,
                fiscal_year=target_fy).first()
            if row is None:
                CompanyFieldValue.objects.create(
                    company=company, field_key=field.field_key, fiscal_year=target_fy,
                    value=after, version=1)
            elif row.value != after:
                row.value = after
                row.version += 1
                row.save(update_fields=['value', 'version', 'updated_at'])
            else:
                continue
            touched = True
            record_field_change(
                target=FieldChange.Target.COMPANY,
                company=company, field_key=field.field_key,
                fiscal_year=target_fy, op=op, value=timer_value,
                before=before, after=after,
                source=FieldLog.Source.FY_TIMER, round_no=0,
                role=FieldChange.Role.OTHER, operator=user,
            )
            if after != before:
                FieldLog.objects.create(
                    company=company, field_key=field.field_key,
                    data_table=field.data_table, event=FieldLog.Event.VALUE_CHANGE,
                    op=op, before_raw=before, after_raw=after,
                    source=FieldLog.Source.FY_TIMER, round_no=0,
                    operator_id=getattr(user, 'id', None),
                    operator_username=getattr(user, 'username', ''),
                )
        if touched:
            any_company_touched = True
            recompute_company_fields(
                company, fiscal_year=fy, operator=user,
                log_source=FieldLog.Source.CALC)
    if any_company_touched:
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'companies', 'updated',
            {'reason': 'fiscal-timer'})
    _run_region_timers(fy=fy, trigger=trigger, user=user)


def _timer_default(field):
    """定时器没有可结转值时的基准值（字段默认值，缺失按类型零值）。"""
    field_type = str(field.field_type or 'NUMBER').upper()
    if field_type == 'BOOLEAN':
        field_type = 'BOOL'
    value = field.default_value
    if field_type == 'NUMBER':
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0
    if field_type == 'BOOL':
        return value if isinstance(value, bool) else False
    if field_type == 'DICT':
        return copy.deepcopy(value) if isinstance(value, dict) else {}
    if field_type == 'LIST':
        return copy.deepcopy(value) if isinstance(value, list) else []
    if field_type in ('TEXT', 'REF', 'DATE'):
        return value if isinstance(value, str) else ''
    return copy.deepcopy(value)


def _timer_base_value(company, field, fy, trigger):
    """计算定时器的基准值：财务字段按财年结转，实体字段取无财年行。"""
    if field.data_table == IndustryField.DataTable.FINANCE:
        if str(trigger) == 'FY_START':
            source_fy = FiscalYear.objects.filter(year__lt=fy.year).order_by('-year').first()
        else:
            source_fy = fy
        if source_fy is not None:
            row = CompanyFieldValue.objects.filter(
                company=company, field_key=field.field_key,
                fiscal_year=source_fy).first()
            if row is not None and row.value is not None:
                return copy.deepcopy(row.value)
        elif str(trigger) == 'FY_START':
            # 首个财年没有往年行；若刚迁入了无财年初始值，则以它为基准。
            row = CompanyFieldValue.objects.filter(
                company=company, field_key=field.field_key,
                fiscal_year=fy).first()
            if row is not None and row.value is not None:
                return copy.deepcopy(row.value)
    else:
        row = CompanyFieldValue.objects.filter(
            company=company, field_key=field.field_key, fiscal_year__isnull=True).first()
        if row is not None and row.value is not None:
            return copy.deepcopy(row.value)
    return _timer_default(field)


def _seed_first_year_finance_values(fy: FiscalYear) -> int:
    """将首个财年开启前暂存在无财年行的财务初始值迁入该财年。

    迁入后立即重算受影响公司的公式字段（按该财年），
    避免初始字段载入后公式字段要等后续落账/改值才出值。
    """
    from apps.competition.companies.models import Company
    from apps.competition.fieldlogs.models import FieldLog
    from apps.competition.industries.models import CompanyFieldValue, IndustryField
    from apps.competition.industries.services import (
        company_industry_field_map, recompute_company_fields)

    all_fields = list(IndustryField.objects.all())
    companies = {company.id: company for company in Company.objects.all()}
    created = 0
    touched: set[int] = set()
    for row in CompanyFieldValue.objects.filter(
            fiscal_year__isnull=True):
        company = companies.get(row.company_id)
        if company is None:
            continue
        definition = company_industry_field_map(
            company, all_fields).get(row.field_key)
        if (definition is None
                or definition.data_table != IndustryField.DataTable.FINANCE):
            continue
        _, was_created = CompanyFieldValue.objects.get_or_create(
            company_id=row.company_id, field_key=row.field_key, fiscal_year=fy,
            defaults={'value': row.value, 'version': 1},
        )
        if was_created:
            created += 1
            touched.add(row.company_id)
    for company_id in sorted(touched):
        recompute_company_fields(
            companies[company_id], fiscal_year=fy, log_source=FieldLog.Source.CALC)
    return created


def _run_region_timers(*, fy, trigger, user):
    """区域字段定时器写入当前财年行（开始/结束都作用于该财年）。"""
    from apps.competition.industries.services import (
        timer_config_problem, timer_reference_problem)
    from apps.competition.regions.models import Region, RegionField, RegionFieldValue
    from apps.competition.regions.services import (
        _write_region_value_raw, lock_region_row, recompute_region_formulas,
    )
    from apps.competition.fieldlogs.models import FieldChange
    from apps.competition.fieldlogs.services import record_field_change
    from plugins_runtime import ops

    all_fields = list(RegionField.objects.all().order_by('id'))
    fields_by_key = {field.field_key: field for field in all_fields}
    field_types = {field.field_key: field.field_type for field in all_fields}
    fields = []
    for field in RegionField.objects.filter(
            timer_enabled=True, timer_trigger=trigger).order_by('id'):
        problem = timer_config_problem(
            field.field_type, enabled=bool(field.timer_enabled),
            trigger=field.timer_trigger, op=field.timer_op,
            value=field.timer_value, value_field=field.timer_value_field,
            has_formula=bool(field.formula))
        if not problem:
            problem = timer_reference_problem(
                field_key=field.field_key, field_type=field.field_type,
                value_field=field.timer_value_field, field_types=field_types)
        if not problem:
            fields.append(field)
    if not fields:
        return
    source_fields = {}
    for field in fields:
        source_key = str(field.timer_value_field or '').strip()
        if source_key:
            source_fields[source_key] = fields_by_key[source_key]
    any_region_touched = False
    for region in Region.objects.all():
        lock_region_row(region.id)
        snapshot = {}
        for field in fields:
            snapshot[field.field_key] = _region_timer_value(region, field, fy)
        for source_key, source_field in source_fields.items():
            if source_key not in snapshot:
                snapshot[source_key] = _region_timer_value(region, source_field, fy)
        touched = False
        for field in fields:
            row = RegionFieldValue.objects.filter(
                region=region, field_key=field.field_key, fiscal_year=fy).first()
            before = snapshot[field.field_key]
            op = str(field.timer_op or '').upper()
            source_key = str(field.timer_value_field or '').strip()
            timer_value = snapshot[source_key] if source_key else field.timer_value
            try:
                after = (copy.deepcopy(timer_value) if op == 'SET'
                         else ops.apply(before, op, copy.deepcopy(timer_value)))
            except Exception:  # noqa: BLE001 - 非法配置已在导入时提示，运行时跳过
                continue
            if row is None:
                _write_region_value_raw(
                    region.id, field.field_key, after, fiscal_year=fy)
            elif row.value != after:
                _write_region_value_raw(
                    region.id, field.field_key, after, fiscal_year=fy)
            else:
                continue
            touched = True
            record_field_change(
                target=FieldChange.Target.REGION,
                region=region, field_key=field.field_key, fiscal_year=fy,
                op=op, value=timer_value, before=before, after=after,
                source=FieldLog.Source.FY_TIMER, round_no=0,
                role=FieldChange.Role.OTHER, operator=user,
            )
            if after != before:
                FieldLog.objects.create(
                    company=None, region=region, field_key=field.field_key,
                    data_table='REGION', event=FieldLog.Event.VALUE_CHANGE,
                    op=op, before_raw=before, after_raw=after,
                    fiscal_year=fy,
                    source=FieldLog.Source.FY_TIMER, round_no=0,
                    operator_id=getattr(user, 'id', None),
                    operator_username=getattr(user, 'username', ''),
                )
        if touched:
            any_region_touched = True
            recompute_region_formulas(region.id, fiscal_year=fy)
    if any_region_touched:
        from apps.common.broadcast import emit_resource_changed_after_commit

        emit_resource_changed_after_commit(
            ctx.get_competition_id(), 'regions', 'updated',
            {'reason': 'fiscal-timer'})


def _region_timer_value(region, field, fiscal_year=None):
    from apps.competition.regions.models import RegionFieldValue

    row = None
    if fiscal_year is not None:
        row = RegionFieldValue.objects.filter(
            region=region, field_key=field.field_key,
            fiscal_year=fiscal_year).first()
    if row is None:
        row = RegionFieldValue.objects.filter(
            region=region, field_key=field.field_key,
            fiscal_year__isnull=True).first()
    if row is not None and row.value is not None:
        return copy.deepcopy(row.value)
    return _timer_default(field)
