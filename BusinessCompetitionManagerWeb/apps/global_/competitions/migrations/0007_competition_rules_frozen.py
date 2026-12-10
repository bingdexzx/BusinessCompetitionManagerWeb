from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('competitions', '0006_role_permissions'),
    ]

    operations = [
        migrations.AddField(
            model_name='competition',
            name='rules_frozen',
            field=models.BooleanField(default=False, verbose_name='规则变更冻结中'),
        ),
        migrations.AddField(
            model_name='competition',
            name='rules_frozen_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='冻结开始时间'),
        ),
        migrations.AddField(
            model_name='competition',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='归档时间'),
        ),
        migrations.AddField(
            model_name='competition',
            name='archived_dump',
            field=models.CharField(blank=True, default='', max_length=500, verbose_name='归档转储路径'),
        ),
    ]
