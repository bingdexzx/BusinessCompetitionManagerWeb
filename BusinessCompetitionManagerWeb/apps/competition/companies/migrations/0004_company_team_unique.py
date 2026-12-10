"""一队一公司：team_id 条件唯一约束。

先检查历史数据；若同一队伍已关联多家公司，迁移直接报错并列出冲突，
要求人工清理后再执行，避免静默丢数据。
"""

from django.db import migrations, models
from django.db.models import Count


def check_duplicate_teams(apps, schema_editor):
    Company = apps.get_model('companies', 'Company')
    alias = schema_editor.connection.alias
    duplicates = (
        Company.objects.using(alias)
        .exclude(team_id__isnull=True)
        .values('team_id')
        .annotate(total=Count('id'))
        .filter(total__gt=1)
        .order_by('team_id')
    )
    conflicts = list(duplicates.values_list('team_id', 'total')[:20])
    if conflicts:
        raise RuntimeError(
            '存在同一队伍关联多家公司，无法添加唯一约束；请先清理以下 team_id：'
            f'{conflicts}'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('companies', '0003_alter_company_region'),
    ]

    operations = [
        migrations.RunPython(check_duplicate_teams, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='company',
            constraint=models.UniqueConstraint(
                condition=models.Q(team_id__isnull=False),
                fields=('team_id',),
                name='uniq_company_team',
            ),
        ),
    ]
