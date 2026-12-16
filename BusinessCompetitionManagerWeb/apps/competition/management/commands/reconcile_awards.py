"""奖项跨库对账：以比赛库 AwardGrant 为权威，补齐全局档案记录并清理无主档案。"""

from django.core.management.base import BaseCommand

from apps.common import context as ctx
from apps.competition.settlement import services as settlement_services
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


class Command(BaseCommand):
    help = '对账并修复奖项发放记录与全局获奖档案'

    def add_arguments(self, parser):
        parser.add_argument(
            '--competition-id', type=int, default=0,
            help='只处理指定比赛；省略则处理全部比赛',
        )
        parser.add_argument(
            '--dry-run', action='store_true', help='只统计待补建/清理数量，不写入',
        )

    def handle(self, *args, **options):
        competition_id = int(options.get('competition_id') or 0)
        dry_run = bool(options.get('dry_run'))
        competitions = (
            Competition.objects.using('default').exclude(db_name='')
            .order_by('id')
        )
        if competition_id:
            competitions = competitions.filter(pk=competition_id)
        for competition in competitions:
            try:
                register_competition_db(competition.db_name)
                ctx.set_competition_context(competition.id, competition.db_name)
                result = settlement_services.reconcile_award_records(
                    competition.id, dry_run=dry_run)
                prefix = '[dry-run] ' if dry_run else ''
                self.stdout.write(
                    f'{prefix}比赛 {competition.id}: 发放 {result["grants"]} 条，'
                    f'补建 {result["created"]} 条档案，清理 {result["removed"]} 条'
                )
            except Exception as exc:  # noqa: BLE001 - 单个比赛失败不影响其他比赛
                self.stderr.write(f'比赛 {competition.id} 对账失败：{exc}')
            finally:
                ctx.clear_request_context()
