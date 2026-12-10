from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0002_package_import_kind'),
    ]

    operations = [
        migrations.AlterField(
            model_name='backgroundjob',
            name='kind',
            field=models.CharField(
                choices=[
                    ('SETTLEMENT', '执行结算'),
                    ('FISCAL_OPEN', '开启财年（含定时器）'),
                    ('FISCAL_CLOSE', '结束财年（含备份）'),
                    ('PACKAGE_IMPORT', '导入比赛包'),
                    ('PACKAGE_CHANGE_IMPORT', '导入比赛包（规则变更审批后）'),
                ],
                max_length=32,
                verbose_name='任务类型',
            ),
        ),
    ]
