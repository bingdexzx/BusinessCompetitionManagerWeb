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


def inspect_balances():
    from django.db.models import Exists, OuterRef
    from apps.competition.contracts.base import _definitions_lookup
    from apps.competition.contracts.effects import _effect_data_table
    from apps.competition.contracts.models import ContractFieldEffect

    definition_for = _definitions_lookup()

    primary = FieldChange.objects.filter(effect_id=OuterRef('pk'), role=FieldChange.Role.EFFECT)
    missing = ContractFieldEffect.objects.filter(~Exists(primary)).select_related('contract__fiscal_year', 'company')
    legacy = {}
    for effect in missing.iterator():
        spec = effect.definition_snapshot or {}
        if (effect.contract.is_backfill and not effect.region_id and
                spec.get('data_table') == 'ENTITY' and spec.get('timer_enabled')):
            continue  # 历史定时器额度只记效果，不写值行。
        contract = effect.contract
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
