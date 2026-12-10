"""跨库引用一致性巡检：多库只存整数 ID，没有外键约束，这里定期找悬挂引用。"""

import json

from django.core.management.base import BaseCommand, CommandError

from apps.common import context as ctx
from apps.competition import provisioning
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


class Command(BaseCommand):
    help = '巡检社团/身份/合同/股票的跨库整数引用是否指向存在的记录'

    def add_arguments(self, parser):
        parser.add_argument('--competition-id', type=int, help='只检查指定比赛')
        parser.add_argument('--limit', type=int, default=200, help='最多输出多少条')
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--fail-on-issues', action='store_true')

    def handle(self, *args, **options):
        limit = max(1, int(options.get('limit') or 200))
        competitions = Competition.objects.all().order_by('id')
        if options.get('competition_id'):
            competitions = competitions.filter(pk=options['competition_id'])
        findings = []
        skipped = []
        for competition in competitions:
            if not competition.db_name or not provisioning.database_exists(competition.db_name):
                skipped.append({'competitionId': competition.id, 'reason': '比赛库不存在'})
                continue
            register_competition_db(competition.db_name)
            ctx.set_competition_context(competition.id, competition.db_name)
            try:
                findings.extend(self._check(competition, limit - len(findings)))
            finally:
                ctx.clear_request_context()
            if len(findings) >= limit:
                break

        payload = {'findings': findings, 'skipped': skipped}
        if options.get('json'):
            self.stdout.write(json.dumps(payload, ensure_ascii=False, default=str))
        else:
            self.stdout.write(f'发现 {len(findings)} 条跨库引用异常')
            for row in findings:
                self.stdout.write(
                    f'比赛 {row["competitionId"]} {row["kind"]}：{row["detail"]}')
            for row in skipped:
                self.stdout.write(f'跳过比赛 {row["competitionId"]}：{row["reason"]}')
        if findings and options.get('fail_on_issues'):
            raise CommandError(f'发现 {len(findings)} 条跨库引用异常')

    def _check(self, competition, remaining):
        from apps.competition.companies.models import Company
        from apps.competition.contracts.models import Contract
        from apps.competition.stock.models import Stock, StockFundsAccount
        from apps.global_.memberships.models import CompetitionMembership
        from apps.global_.teams.models import Team

        if remaining <= 0:
            return []
        company_ids = set(Company.objects.values_list('id', flat=True))
        team_ids = set(Team.objects.filter(competition_id=competition.id)
                       .values_list('id', flat=True))
        out = []

        def add(kind, detail):
            if len(out) < remaining:
                out.append({'competitionId': competition.id, 'kind': kind, 'detail': detail})

        for team in (Team.objects.filter(competition_id=competition.id,
                                         company_id__isnull=False)
                     .exclude(company_id__in=company_ids)):
            add('team.company_id', f'队伍 {team.id}「{team.name}」指向不存在的公司 {team.company_id}')

        for membership in CompetitionMembership.objects.filter(
                competition_id=competition.id, is_active=True):
            for company_id in (membership.managed_companies or []):
                try:
                    company_id = int(company_id)
                except (TypeError, ValueError):
                    add('membership.managed_companies',
                        f'身份 {membership.id} 的所辖公司 {company_id!r} 不是整数')
                    continue
                if company_id not in company_ids:
                    add('membership.managed_companies',
                        f'身份 {membership.id}（{membership.user_id}）所辖公司 {company_id} 不存在')

        for contract in Contract.objects.filter(deleted_at__isnull=True):
            for party in (contract.parties or []):
                company_id = party.get('companyId')
                if company_id is None:
                    continue
                try:
                    company_id = int(company_id)
                except (TypeError, ValueError):
                    add('contract.parties', f'合同 {contract.id} 的参与方公司 {company_id!r} 非法')
                    continue
                if company_id not in company_ids:
                    add('contract.parties',
                        f'合同 {contract.id} 的参与方公司 {company_id} 不存在')

        for stock in Stock.objects.filter(company_id__isnull=False).exclude(company_id__in=company_ids):
            add('stock.company_id', f'股票 {stock.code} 指向不存在的公司 {stock.company_id}')
        for account in (StockFundsAccount.objects.filter(company_id__isnull=False)
                        .exclude(company_id__in=company_ids)):
            add('stock.account.company_id',
                f'资金账户 {account.id}「{account.name}」指向不存在的公司 {account.company_id}')

        for company in Company.objects.filter(team_id__isnull=False).exclude(team_id__in=team_ids):
            add('company.team_id', f'公司 {company.id}「{company.name}」指向不存在的队伍 {company.team_id}')
        return out
