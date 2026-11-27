# 区域字段支持公式（2026-11）：formula 由引擎按同区域其它字段重算

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('regions', '0003_alter_regionfield_options_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='regionfield',
            name='formula',
            field=models.CharField(blank=True, default='', max_length=500,
                                   verbose_name='计算公式'),
        ),
    ]
