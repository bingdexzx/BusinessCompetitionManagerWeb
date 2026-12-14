# 行业 PE 从「单公司单字段 + 随机 PE」改为「多选公司产业字段求平均」。

from django.db import migrations, models


def copy_pb_refs(apps, schema_editor):
    """把旧的 pbCompanyId + pbFieldId 联动转成新的 pe_field_refs（单条）。"""
    Stock = apps.get_model('stock', 'Stock')
    alias = schema_editor.connection.alias
    rows = (
        Stock.objects.using(alias)
        .exclude(pb_company_id__isnull=True)
        .exclude(pb_field_id__isnull=True)
    )
    for stock in rows.iterator():
        if stock.pe_field_refs:
            continue
        stock.pe_field_refs = [{
            'companyId': stock.pb_company_id,
            'fieldId': stock.pb_field_id,
        }]
        stock.save(using=alias, update_fields=['pe_field_refs'])


def restore_pb_refs(apps, schema_editor):
    """回滚：取 pe_field_refs 的第一项写回旧字段。"""
    Stock = apps.get_model('stock', 'Stock')
    alias = schema_editor.connection.alias
    for stock in Stock.objects.using(alias).exclude(pe_field_refs=[]).iterator():
        refs = stock.pe_field_refs or []
        if not refs:
            continue
        first = refs[0]
        stock.pb_company_id = first.get('companyId')
        stock.pb_field_id = first.get('fieldId')
        stock.save(using=alias, update_fields=['pb_company_id', 'pb_field_id'])


class Migration(migrations.Migration):

    dependencies = [
        ('stock', '0002_rename_long_index_names'),
    ]

    operations = [
        migrations.AddField(
            model_name='stock',
            name='pe_field_refs',
            field=models.JSONField(blank=True, default=list, verbose_name='PE 绑定产业字段值'),
        ),
        migrations.RunPython(copy_pb_refs, restore_pb_refs),
        migrations.RemoveField(
            model_name='stock',
            name='pb_company_id',
        ),
        migrations.RemoveField(
            model_name='stock',
            name='pb_field_id',
        ),
        migrations.RemoveField(
            model_name='stock',
            name='pb_random',
        ),
        migrations.AlterField(
            model_name='stock',
            name='industry_avg_carbon',
            field=models.FloatField(verbose_name='区域平均碳排'),
        ),
        migrations.AlterField(
            model_name='stock',
            name='industry_avg_carbon_refs',
            field=models.CharField(blank=True, max_length=1024, null=True, verbose_name='区域碳排均值绑定引用'),
        ),
    ]
