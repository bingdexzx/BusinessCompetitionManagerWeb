import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companies', '0004_company_team_unique'),
        ('fiscal', '0001_initial'),
        ('regions', '0009_remove_consumerdemand_product_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='FiscalFieldSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('stage', models.CharField(choices=[('OPEN', '财年开始'), ('CLOSE', '财年结束')], max_length=8, verbose_name='快照阶段')),
                ('scope', models.CharField(choices=[('COMPANY', '公司字段'), ('REGION', '区域字段')], max_length=8, verbose_name='快照范围')),
                ('field_key', models.CharField(max_length=64, verbose_name='字段键')),
                ('value', models.JSONField(blank=True, null=True, verbose_name='值')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('company', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='fiscal_field_snapshots', to='companies.company', verbose_name='公司')),
                ('fiscal_year', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='field_snapshots', to='fiscal.fiscalyear', verbose_name='财年')),
                ('region', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='fiscal_field_snapshots', to='regions.region', verbose_name='区域')),
            ],
            options={
                'verbose_name': '财年字段快照',
                'verbose_name_plural': '财年字段快照',
                'ordering': ['fiscal_year_id', 'stage', 'scope', 'company_id', 'region_id', 'field_key'],
                'indexes': [models.Index(fields=['fiscal_year', 'stage', 'scope'], name='idx_ffs_year_stage_scope'), models.Index(fields=['company', 'field_key'], name='idx_ffs_company_field'), models.Index(fields=['region', 'field_key'], name='idx_ffs_region_field')],
                'constraints': [models.UniqueConstraint(condition=models.Q(('scope', 'COMPANY')), fields=('fiscal_year', 'stage', 'company', 'field_key'), name='uniq_company_field_snapshot'), models.UniqueConstraint(condition=models.Q(('scope', 'REGION')), fields=('fiscal_year', 'stage', 'region', 'field_key'), name='uniq_region_field_snapshot'), models.CheckConstraint(condition=models.Q(models.Q(('company__isnull', False), ('region__isnull', True), ('scope', 'COMPANY')), models.Q(('company__isnull', True), ('region__isnull', False), ('scope', 'REGION')), _connector='OR'), name='ck_fiscal_field_snapshot_owner')],
            },
        ),
    ]
