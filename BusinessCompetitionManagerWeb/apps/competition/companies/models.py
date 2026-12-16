"""公司：队伍映射出的参赛主体（比赛库模型）。

跨库引用（teamId / 用户）一律存全局库的整数 ID，不建外键（一个比赛一个库）。
"""

from django.db import models


class Company(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', '参赛中'
        WITHDRAWN = 'WITHDRAWN', '退赛'
        ARCHIVED = 'ARCHIVED', '归档'

    name = models.CharField('公司名称', max_length=120)
    industry_key = models.CharField('产业类型', max_length=64, blank=True)  # 来自产业插件
    team_id = models.BigIntegerField('队伍 ID（全局库）', null=True, blank=True)
    region = models.ForeignKey(
        'regions.Region', verbose_name='区域', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='companies')
    status = models.CharField('状态', max_length=16, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '公司'
        verbose_name_plural = '公司'
        ordering = ['id']
        constraints = [
            # 一队一公司：同一比赛库内 team_id 只能对应一家公司（空值不受限）
            models.UniqueConstraint(
                fields=['team_id'],
                condition=models.Q(team_id__isnull=False),
                name='uniq_company_team',
            ),
        ]
        indexes = [
            # 0002 用裸 SQL 把 region_id 改成外键时没建索引：按区域筛公司（总览/重算）走全表扫
            models.Index(fields=['region'], name='idx_companies_region'),
        ]

    def __str__(self):
        return self.name
