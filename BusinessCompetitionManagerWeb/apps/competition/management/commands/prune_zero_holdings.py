"""清理长期保留的 0 股持仓行（delta 墓碑，快照重建后即可删除）。"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.common import context as ctx
from apps.competition import provisioning
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


class Command(BaseCommand):
    help = '清理 shares<=0 且超过保留天数的股票持仓行'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=7, help='保留天数（默认 7）')
        parser.add_argument('--competition-id', type=int, help='只处理指定比赛')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=max(0, int(options.get('days') or 7)))
        competitions = Competition.objects.all().order_by('id')
        if options.get('competition_id'):
            competitions = competitions.filter(pk=options['competition_id'])
        total = 0
        for competition in competitions:
            if not competition.db_name or not provisioning.database_exists(competition.db_name):
                continue
            register_competition_db(competition.db_name)
            ctx.set_competition_context(competition.id, competition.db_name)
            try:
                from apps.competition.stock.models import StockHolding

                qs = StockHolding.objects.filter(shares__lte=0, updated_at__lt=cutoff)
                count = qs.count()
                if count and not options.get('dry_run'):
                    qs.delete()
                total += count
                if count:
                    self.stdout.write(f'比赛 {competition.id}：清理 {count} 条 0 股持仓')
            finally:
                ctx.clear_request_context()
        self.stdout.write(f'共清理 {total} 条 0 股持仓')
