from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('packages', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='PackageChangeRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('file_name', models.CharField(max_length=255, verbose_name='文件名')),
                ('file_path', models.CharField(max_length=500, verbose_name='存储路径')),
                ('sha256', models.CharField(blank=True, default='', max_length=64, verbose_name='SHA-256')),
                ('status', models.CharField(choices=[('PENDING', '待审批'), ('APPROVED', '已批准（导入中）'), ('IMPORTED', '已导入'), ('REJECTED', '已拒绝'), ('FAILED', '导入失败')], default='PENDING', max_length=16, verbose_name='状态')),
                ('requested_by', models.BigIntegerField(blank=True, null=True, verbose_name='申请人（全局库用户 ID）')),
                ('requested_by_username', models.CharField(blank=True, max_length=150, verbose_name='申请人用户名')),
                ('reviewed_by', models.BigIntegerField(blank=True, null=True, verbose_name='审批人（全局库用户 ID）')),
                ('reviewed_by_username', models.CharField(blank=True, max_length=150, verbose_name='审批人用户名')),
                ('reason', models.TextField(blank=True, default='', verbose_name='申请理由')),
                ('review_note', models.TextField(blank=True, default='', verbose_name='审批意见')),
                ('import_report', models.JSONField(blank=True, default=dict, verbose_name='导入报告')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('reviewed_at', models.DateTimeField(blank=True, null=True, verbose_name='审批时间')),
                ('finished_at', models.DateTimeField(blank=True, null=True, verbose_name='完成时间')),
                ('competition', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='package_change_requests', to='competitions.competition', verbose_name='比赛')),
                ('package', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='change_requests', to='packages.package', verbose_name='导入结果')),
            ],
            options={
                'verbose_name': '比赛包变更申请',
                'verbose_name_plural': '比赛包变更申请',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['competition', 'status'], name='pkgchg_comp_status_idx')],
            },
        ),
    ]
