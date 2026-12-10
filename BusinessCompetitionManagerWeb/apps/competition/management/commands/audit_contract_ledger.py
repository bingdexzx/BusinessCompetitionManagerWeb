"""账本巡检：扫描合同效果链重演值与真实字段值的 drift。

账本不是复式会计账本；这里检查的是「按当前有效轮次重放效果链后，应得值」与
「公司字段真实值」是否一致。回滚/补录/手工修改都可能让两者偏离，巡检用于尽早发现。
"""

import json

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F

from apps.common import context as ctx
from apps.competition import provisioning
from apps.competition.contracts.ledger import field_chains
from apps.competition.contracts.models import ContractFieldEffect
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


class Command(BaseCommand):
    help = '巡检合同账本重演值 drift（按比赛库逐场检查）'

    def add_arguments(self, parser):
        parser.add_argument('--competition-id', type=int, help='只检查指定比赛')
        parser.add_argument('--limit', type=int, default=200, help='最多输出多少条 drift')
        parser.add_argument('--json', action='store_true', help='输出 JSON')
        parser.add_argument('--fail-on-drift', action='store_true',
                            help='发现 drift 时以非 0 退出（供定时任务告警）')

    def handle(self, *args, **options):
        limit = max(1, int(options.get('limit') or 200))
        competitions = Competition.objects.all().order_by('id')
        if options.get('competition_id'):
            competitions = competitions.filter(pk=options['competition_id'])

        findings = []
        skipped = []
        for competition in competitions:
            if not competition.db_name:
                skipped.append({'competitionId': competition.id, 'reason': '无 db_name'})
                continue
            if not provisioning.database_exists(competition.db_name):
                skipped.append({'competitionId': competition.id, 'reason': '比赛库不存在'})
                continue
            register_competition_db(competition.db_name)
            ctx.set_competition_context(competition.id, competition.db_name)
            try:
                pairs = set(
                    ContractFieldEffect.objects
                    .filter(round_no=F('contract__round_no'),
                            contract__deleted_at__isnull=True)
                    .values_list('company_id', 'field_key')
                )
                chains = field_chains(pairs)
                for (company_id, field_key), chain in chains.items():
                    drift = chain.get('drift')
                    if drift is None:
                        continue
                    try:
                        if abs(float(drift)) <= 1e-6:
                            continue
                    except (TypeError, ValueError):
                        continue
                    nodes = chain.get('nodes') or []
                    findings.append({
                        'competitionId': competition.id,
                        'competitionName': competition.name,
                        'companyId': company_id,
                        'fieldKey': field_key,
                        'currentValue': chain.get('currentValue'),
                        'replayValue': chain.get('replayValue'),
                        'drift': drift,
                        'contractIds': sorted({n.get('contractId') for n in nodes if n.get('contractId')}),
                    })
                    if len(findings) >= limit:
                        break
            finally:
                ctx.clear_request_context()
            if len(findings) >= limit:
                break

        if options.get('json'):
            self.stdout.write(json.dumps(
                {'findings': findings, 'skipped': skipped}, ensure_ascii=False, default=str))
        else:
            self.stdout.write(f'检查到 {len(findings)} 条 drift')
            for row in findings:
                self.stdout.write(
                    f'比赛 {row["competitionId"]} 公司 {row["companyId"]} 字段 {row["fieldKey"]} '
                    f'当前 {row["currentValue"]!r} 重演 {row["replayValue"]!r} drift {row["drift"]!r} '
                    f'合同 {row["contractIds"]}'
                )
            for row in skipped:
                self.stdout.write(f'跳过比赛 {row["competitionId"]}：{row["reason"]}')
        if findings and options.get('fail_on_drift'):
            raise CommandError(f'发现 {len(findings)} 条账本 drift')
