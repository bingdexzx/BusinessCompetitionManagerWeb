from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('industries', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='industryfield',
            name='field_type',
            field=models.CharField(
                choices=[('NUMBER', '数值'), ('TEXT', '文本'), ('BOOL', '布尔'),
                         ('REF', '引用'), ('DATE', '日期'), ('DICT', '字典'),
                         ('LIST', '列表')],
                default='NUMBER', max_length=16, verbose_name='数据类型'),
        ),
    ]
