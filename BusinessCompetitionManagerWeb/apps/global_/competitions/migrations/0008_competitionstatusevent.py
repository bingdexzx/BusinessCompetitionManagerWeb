from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('competitions', '0007_competition_rules_frozen'),
    ]

    operations = [
        migrations.CreateModel(
            name='CompetitionStatusEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('from_status', models.CharField(blank=True, default='', max_length=32, verbose_name='原状态')),
                ('to_status', models.CharField(max_length=32, verbose_name='新状态')),
                ('action', models.CharField(default='TRANSITION', max_length=16, verbose_name='动作')),
                ('note', models.TextField(blank=True, default='', verbose_name='说明')),
                ('actor_id', models.BigIntegerField(blank=True, null=True, verbose_name='操作人（全局库用户 ID）')),
                ('actor_username', models.CharField(blank=True, max_length=150, verbose_name='操作人用户名')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='时间')),
                ('competition', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='status_events', to='competitions.competition', verbose_name='比赛')),
            ],
            options={
                'verbose_name': '比赛状态事件',
                'verbose_name_plural': '比赛状态事件',
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['competition', 'created_at'], name='comp_status_evt_idx')],
            },
        ),
    ]
