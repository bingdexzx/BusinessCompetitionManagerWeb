"""字段日志（§14.2 field_logs，比赛库，只增不删，随比赛归档）。

记录两类事件（决策 D17）：
1. 值变更（VALUE_CHANGE）——含变更前后值、来源动作、操作者；
2. 结构变更（SCHEMA_CHANGE）——产业字段定义/结构变更（插件迁移）。

所有日志必含**用户（系统级）、设备信息、时间**（§14.1）；与
contract_field_effects 按 traceId 互链（合同视角 ↔ 字段视角）。
"""

from django.db import models


class FieldLog(models.Model):
    class Event(models.TextChoices):
        VALUE_CHANGE = 'VALUE_CHANGE', '值变更'
        SCHEMA_CHANGE = 'SCHEMA_CHANGE', '结构变更'

    class Source(models.TextChoices):
        CONTRACT_POST = 'CONTRACT_POST', '合同落账'
        CONTRACT_ROLLBACK = 'CONTRACT_ROLLBACK', '合同回滚'
        CONTRACT_REPOST = 'CONTRACT_REPOST', '合同重落账'
        BACKFILL_SYNC = 'BACKFILL_SYNC', '补录同步'
        FY_TIMER = 'FY_TIMER', '财年定时器'
        CALC = 'CALC', '公式重算'
        STOCK = 'STOCK', '股票结算'
        MANUAL = 'MANUAL', '手工修改'
        SCHEMA_MIGRATE = 'SCHEMA_MIGRATE', '结构迁移'

    company = models.ForeignKey(
        'companies.Company', on_delete=models.PROTECT, null=True, blank=True,
        related_name='field_logs',
    )  # 结构变更（SCHEMA_CHANGE）可不指向单个公司
    region = models.ForeignKey(
        'regions.Region', verbose_name='区域', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='field_logs',
    )  # 区域字段（REGION）变更指向区域；普通公司字段为空
    fiscal_year = models.ForeignKey(
        'fiscal.FiscalYear', verbose_name='财年', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='field_logs',
    )  # 区域字段/财年目标值审计；公司无财年行等历史数据可为空
    field_key = models.CharField('字段键', max_length=64)
    data_table = models.CharField('数据表归属', max_length=16, blank=True)  # ENTITY / FINANCE
    event = models.CharField('事件类型', max_length=16, choices=Event.choices)
    op = models.CharField('操作', max_length=16, blank=True)  # ADD / SUB / SET / MIGRATE ...
    before_raw = models.JSONField('变更前值', null=True, blank=True)
    after_raw = models.JSONField('变更后值', null=True, blank=True)
    source = models.CharField('来源动作', max_length=32, choices=Source.choices)
    contract = models.ForeignKey(
        'contracts.Contract', on_delete=models.SET_NULL, null=True, blank=True, related_name='field_logs',
    )
    round_no = models.PositiveIntegerField('轮次', default=0)
    operator_id = models.BigIntegerField('操作者（全局库用户 ID）', null=True, blank=True)
    operator_username = models.CharField('操作者用户名', max_length=150, blank=True)
    device_snapshot = models.JSONField('设备快照', default=dict, blank=True)
    ip = models.GenericIPAddressField('IP', null=True, blank=True)
    trace_id = models.CharField('请求关联 ID', max_length=64, blank=True, db_index=True)
    occurred_at = models.DateTimeField('时间', auto_now_add=True)

    class Meta:
        verbose_name = '字段日志'
        verbose_name_plural = '字段日志'
        ordering = ['-occurred_at']
        indexes = [
            models.Index(fields=['company', 'field_key', 'occurred_at']),
            # contract 单列索引由 ForeignKey 自动生成（contract_id），无需重复声明
            models.Index(fields=['operator_id', 'occurred_at']),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError('字段日志只增不删（禁止更新）')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('字段日志只增不删（禁止删除）')


class FieldChange(models.Model):
    """可按顺序重放的字段变更链。

    与 FieldLog 的展示审计不同，这里保存每次写入的算子语义（``op`` + ``value_raw``）
    和目标值行（公司/区域、字段键、财年；无财年行为空），供旧的 SET 效果回滚后
    重放后续人工、合同、股票、定时器、补录同步等修改。
    """

    class Target(models.TextChoices):
        COMPANY = 'COMPANY', '公司字段'
        REGION = 'REGION', '区域字段'

    class Role(models.TextChoices):
        EFFECT = 'EFFECT', '合同效果'
        BACKFILL_SYNC = 'BACKFILL_SYNC', '补录同步'
        ROLLBACK = 'ROLLBACK', '合同回滚'
        OTHER = 'OTHER', '其他变更'

    target = models.CharField('变更目标', max_length=16, choices=Target.choices)
    company = models.ForeignKey(
        'companies.Company', verbose_name='公司', null=True, blank=True,
        on_delete=models.CASCADE, related_name='field_changes',
    )
    region = models.ForeignKey(
        'regions.Region', verbose_name='区域', null=True, blank=True,
        on_delete=models.CASCADE, related_name='field_changes',
    )
    field_key = models.CharField('字段键', max_length=64)
    fiscal_year = models.ForeignKey(
        'fiscal.FiscalYear', verbose_name='目标财年', null=True, blank=True,
        on_delete=models.CASCADE, related_name='field_changes',
    )
    op = models.CharField('操作', max_length=8)
    value_raw = models.JSONField('操作值', null=True, blank=True)
    before_raw = models.JSONField('操作前值', null=True, blank=True)
    after_raw = models.JSONField('操作后值', null=True, blank=True)
    source = models.CharField('来源动作', max_length=32, choices=FieldLog.Source.choices)
    contract = models.ForeignKey(
        'contracts.Contract', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='field_changes',
    )
    effect = models.ForeignKey(
        'contracts.ContractFieldEffect', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='field_changes',
    )
    round_no = models.PositiveIntegerField('轮次', default=0)
    role = models.CharField('变更角色', max_length=16, choices=Role.choices, default=Role.OTHER)
    operator_id = models.BigIntegerField('操作者（全局库用户 ID）', null=True, blank=True)
    operator_username = models.CharField('操作者用户名', max_length=150, blank=True)
    created_at = models.DateTimeField('时间', auto_now_add=True)

    class Meta:
        verbose_name = '字段变更链'
        verbose_name_plural = '字段变更链'
        ordering = ['id']
        indexes = [
            models.Index(
                fields=['target', 'company', 'field_key', 'fiscal_year', 'id'],
                name='idx_fieldchange_company_chain',
            ),
            models.Index(
                fields=['target', 'region', 'field_key', 'fiscal_year', 'id'],
                name='idx_fieldchange_region_chain',
            ),
            models.Index(fields=['effect', 'role'], name='idx_fieldchange_effect_role'),
        ]
