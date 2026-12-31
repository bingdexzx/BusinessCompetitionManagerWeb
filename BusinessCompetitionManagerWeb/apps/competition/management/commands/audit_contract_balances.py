"""只读检查指定比赛中有合同效果的字段，不根据差异自动改账。"""
import json
from itertools import chain

from django.core.management.base import BaseCommand, CommandError
from apps.common import context as ctx
from apps.competition import provisioning
from apps.competition.fieldlogs.models import FieldChange
from apps.competition.contracts.errors import ContractError
from apps.competition.fieldlogs.services import complete_history, legacy_change, replay_value, value_history
from apps.competition.industries.models import CompanyFieldValue
from apps.competition.regions.models import RegionFieldValue
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


def _link_errors(effect, changes, scopes):
    """余额自洽仍可能缺记录，按效果和轮次核对原始、同步、撤销三类流水。"""
    from apps.competition.contracts.models import ContractRollback

    contract = effect.contract
    inactive = (contract.status == 'CANCELLED' or contract.deleted_at is not None
                or effect.round_no != contract.round_no)
    primary = [r for r in changes if r.role == FieldChange.Role.EFFECT]
    syncs = [r for r in changes if r.role == FieldChange.Role.BACKFILL_SYNC]
    reversals = [r for r in changes if r.role == FieldChange.Role.ROLLBACK]
    if any((r.contract_id, r.round_no, r.company_id, r.region_id, r.field_key) !=
           (effect.contract_id, effect.round_no, effect.company_id, effect.region_id, effect.field_key)
           for r in changes):
        yield '流水归属与合同效果不匹配'
    if len(primary) > 1:
        yield '原始流水重复'
    record = getattr(effect, 'backfill_sync', None)
    if effect.backfill_sync_expected:
        if record is None:
            yield '缺少补录同步记录'
        if len(syncs) != 1:
            yield '补录同步流水缺失或重复'
        elif record and (record.contract_id != effect.contract_id or
                         record.fiscal_year_id != syncs[0].fiscal_year_id or
                         record.before_raw != syncs[0].before_raw or record.after_raw != syncs[0].after_raw):
            yield '补录同步记录与流水不匹配'
    elif record or syncs:
        yield '存在非预期补录同步记录'
    if not inactive:
        if reversals or scopes:
            yield '生效轮次存在撤销记录'
        return
    if ContractRollback.Scope.ROUND not in scopes:
        yield '缺少轮次撤销记录'
    if effect.backfill_sync_expected and ContractRollback.Scope.BACKFILL_SYNC not in scopes:
        yield '缺少同步撤销记录'
    if sorted((r.fiscal_year_id or 0) for r in reversals) != sorted(
            (r.fiscal_year_id or 0) for r in primary + syncs):
        yield '撤销流水缺失、重复或财年不匹配'


def inspect_balances():
    from apps.competition.contracts.base import _definitions_lookup
    from apps.competition.contracts.effects import _effect_data_table
    from apps.competition.contracts.models import ContractFieldEffect, ContractRollback

    definition_for = _definitions_lookup()

    scopes = {}
    for cid, number, scope in ContractRollback.objects.values_list('contract_id', 'round_no', 'scope'):
        scopes.setdefault((cid, number), set()).add(scope)
    effects = ContractFieldEffect.objects.select_related(
        'contract__fiscal_year', 'company', 'backfill_sync').prefetch_related('field_changes')
    legacy = {}
    for effect in effects.iterator(chunk_size=500):
        spec = effect.definition_snapshot or {}
        if (effect.contract.is_backfill and not effect.region_id and
                spec.get('data_table') == 'ENTITY' and spec.get('timer_enabled')):
            continue  # 历史定时器额度只记效果，不写值行。
        contract = effect.contract
        changes = list(effect.field_changes.all())
        for error in _link_errors(effect, changes, scopes.get((contract.pk, effect.round_no), set())):
            yield dict(error=error, effectId=effect.pk, contractId=contract.pk,
                       field=effect.field_key, round=effect.round_no)
        record = getattr(effect, 'backfill_sync', None)
        if record and not any(r.role == FieldChange.Role.BACKFILL_SYNC for r in changes):
            # 同步流水本身丢失时，值行不会进入下面的重放。给出实际值和最后可核实的同步值。
            values = (RegionFieldValue.objects.filter(region_id=effect.region_id) if effect.region_id
                      else CompanyFieldValue.objects.filter(company_id=effect.company_id))
            actual = values.filter(field_key=effect.field_key, fiscal_year_id=record.fiscal_year_id
                                   ).values_list('value', flat=True).first()
            if actual != record.after_raw:
                yield dict(error='同步流水缺失，需核对同步后变动', effectId=effect.pk,
                           contractId=contract.pk, field=effect.field_key, fiscalYearId=record.fiscal_year_id,
                           lastSync=record.after_raw, actual=actual)
        if any(r.role == FieldChange.Role.EFFECT for r in changes):
            continue
        if (not contract.is_backfill and not contract.deleted_at
                and contract.status != 'CANCELLED' and contract.round_no == effect.round_no):
            year = contract.fiscal_year
            if not effect.region_id and _effect_data_table(effect, effect.company, definition_for) != 'FINANCE':
                year = None
            change = legacy_change(effect, year)
            key = (change.target, change.region_id or change.company_id, change.field_key, change.fiscal_year_id)
            legacy.setdefault(key, []).append(change)
        yield dict(error='缺少原始流水，需按历史效果复核', effectId=effect.pk,
                   contractId=effect.contract_id, field=effect.field_key, round=effect.round_no)

    seen = set()
    tracked = FieldChange.objects.filter(effect_id__isnull=False).iterator()
    # 只有旧合同效果的值行也要核对余额，并纳入可能存在的手工变更。
    for item in chain(tracked, (group[0] for group in legacy.values())):
        company = item.target == FieldChange.Target.COMPANY
        target = item.company_id if company else item.region_id
        key = (item.target, target, item.field_key, item.fiscal_year_id)
        if key in seen:
            continue
        seen.add(key)
        rows = complete_history(list(value_history(item)), legacy.get(key, ()))
        values = (CompanyFieldValue.objects.filter(company_id=target) if company
                  else RegionFieldValue.objects.filter(region_id=target))
        row = values.filter(field_key=item.field_key, fiscal_year_id=item.fiscal_year_id).first()
        report = dict(key=key, actual=row.value if row else None)
        try:
            expected = replay_value(rows)
        except (ContractError, ValueError, TypeError, ArithmeticError) as exc:
            yield dict(report, error=str(exc))
            continue
        gaps = [b.pk for a, b in zip(rows, rows[1:]) if a.after_raw != b.before_raw]
        if gaps or not row or row.value != expected or rows[-1].after_raw != row.value:
            yield dict(report, expected=expected, gaps=gaps)


class Command(BaseCommand):
    help = '只读检查合同字段余额及流水断点，输出 JSON 行'

    def add_arguments(self, parser):
        parser.add_argument('--competition-id', required=True, type=int)

    def handle(self, *args, **options):
        competition = Competition.objects.get(pk=options['competition_id'])
        if not competition.db_name or not provisioning.database_exists(competition.db_name):
            raise CommandError('比赛库不存在')
        register_competition_db(competition.db_name)
        ctx.set_competition_context(competition.pk, competition.db_name)
        try:
            count = 0
            for finding in inspect_balances():
                self.stdout.write(json.dumps(finding, ensure_ascii=False))
                count += 1
            self.stderr.write(f'需核查 {count} 项，未修改数据')
        finally:
            ctx.clear_request_context()
