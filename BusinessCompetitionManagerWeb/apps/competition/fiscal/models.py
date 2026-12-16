"""财年与快照。

- 开启财年 → 触发财年定时器（FY_START）；
- 结束财年 → 先执行 FY_END 定时器，再**自动备份一次各公司字段数据表**（实体信息表 + 财务报表整表快照）；
- 财年开始和结束时，另按字段级别记录公司字段、区域字段的全量快照；
- 补录合同以「所补录财年末备份快照」为执行基准。
"""

from django.db import models


class FiscalYear(models.Model):
    class Status(models.TextChoices):
        OPEN = 'OPEN', '进行中'
        CLOSED = 'CLOSED', '已结束'
        BACKFILL = 'BACKFILL', '补录期'

    year = models.PositiveIntegerField('财年序号')
    status = models.CharField('状态', max_length=16, choices=Status.choices, default=Status.OPEN)
    opened_at = models.DateTimeField('开启时间', auto_now_add=True)
    closed_at = models.DateTimeField('结束时间', null=True, blank=True)

    class Meta:
        verbose_name = '财年'
        verbose_name_plural = '财年'
        constraints = [models.UniqueConstraint(fields=['year'], name='uniq_fiscal_year')]
        ordering = ['year']


class FiscalYearBackup(models.Model):
    """结束财年自动备份的各公司字段数据表快照。"""

    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.CASCADE, related_name='backups')
    company = models.ForeignKey('companies.Company', on_delete=models.CASCADE, related_name='fiscal_backups')
    snapshot = models.JSONField('快照（实体信息表+财务报表）', default=dict)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '财年备份'
        verbose_name_plural = '财年备份'
        constraints = [
            models.UniqueConstraint(fields=['fiscal_year', 'company'], name='uniq_fiscal_company_backup'),
        ]


class FiscalFieldSnapshot(models.Model):
    """财年字段快照：财年开始/结束时记录公司或区域的每个字段值。

    与 ``FiscalYearBackup`` 的用途区分：备份表用于补录时还原公司字段整表；
    本表用于按财年、阶段、主体、字段直接查询历史值（包括区域字段和公司实体字段）。
    """

    class Stage(models.TextChoices):
        OPEN = 'OPEN', '财年开始'
        CLOSE = 'CLOSE', '财年结束'

    class Scope(models.TextChoices):
        COMPANY = 'COMPANY', '公司字段'
        REGION = 'REGION', '区域字段'

    fiscal_year = models.ForeignKey(
        FiscalYear, verbose_name='财年', on_delete=models.CASCADE,
        related_name='field_snapshots',
    )
    stage = models.CharField('快照阶段', max_length=8, choices=Stage.choices)
    scope = models.CharField('快照范围', max_length=8, choices=Scope.choices)
    company = models.ForeignKey(
        'companies.Company', verbose_name='公司', null=True, blank=True,
        on_delete=models.CASCADE, related_name='fiscal_field_snapshots',
    )
    region = models.ForeignKey(
        'regions.Region', verbose_name='区域', null=True, blank=True,
        on_delete=models.CASCADE, related_name='fiscal_field_snapshots',
    )
    field_key = models.CharField('字段键', max_length=64)
    value = models.JSONField('值', null=True, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '财年字段快照'
        verbose_name_plural = '财年字段快照'
        ordering = ['fiscal_year_id', 'stage', 'scope', 'company_id', 'region_id', 'field_key']
        constraints = [
            models.UniqueConstraint(
                fields=['fiscal_year', 'stage', 'company', 'field_key'],
                condition=models.Q(scope='COMPANY'),
                name='uniq_company_field_snapshot',
            ),
            models.UniqueConstraint(
                fields=['fiscal_year', 'stage', 'region', 'field_key'],
                condition=models.Q(scope='REGION'),
                name='uniq_region_field_snapshot',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(scope='COMPANY', company__isnull=False, region__isnull=True)
                    | models.Q(scope='REGION', company__isnull=True, region__isnull=False)
                ),
                name='ck_fiscal_field_snapshot_owner',
            ),
        ]
        indexes = [
            models.Index(
                fields=['fiscal_year', 'stage', 'scope'],
                name='idx_ffs_year_stage_scope',
            ),
            models.Index(fields=['company', 'field_key'], name='idx_ffs_company_field'),
            models.Index(fields=['region', 'field_key'], name='idx_ffs_region_field'),
        ]
