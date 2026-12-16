"""按已导入的产业插件回填公司字段的产业归属（共享/专属字段）。"""

from django.core.management.base import BaseCommand

from apps.common import context as ctx
from apps.competition.industries import services
from apps.global_.competitions.models import Competition
from BusinessCompetitionManagerWeb.settings.databases import register_competition_db


class Command(BaseCommand):
    help = '从当前比赛包产业插件回填 IndustryField.industry_keys（旧数据迁移用）'

    def add_arguments(self, parser):
        parser.add_argument(
            '--competition-id', type=int, default=0,
            help='只处理指定比赛；省略则处理全部比赛',
        )

    def handle(self, *args, **options):
        competition_id = int(options.get('competition_id') or 0)
        qs = Competition.objects.using('default').all().order_by('id')
        if competition_id:
            qs = qs.filter(pk=competition_id)
        for competition in qs:
            if not competition.db_name:
                continue
            try:
                register_competition_db(competition.db_name)
                ctx.set_competition_context(competition.id, competition.db_name)
                result = services.rebuild_industry_field_memberships(competition)
                self.stdout.write(
                    f'比赛 {competition.id}: {result["industries"]} '
                    f'更新 {result["updatedFields"]} 个字段')
            except Exception as exc:  # noqa: BLE001 - 单个比赛失败不影响其他比赛
                self.stderr.write(f'比赛 {competition.id} 回填失败：{exc}')
            finally:
                ctx.clear_request_context()
