"""合同与状态机模型（比赛库）。

状态：DRAFT → PENDING_PARTY_1..N → PENDING_EXEC → EXECUTED → POSTED
修改环：POSTED → MOD_APPLYING → MOD_EDITING → MOD_REVIEWING → MOD_SIGNING → PENDING_EXEC
终止申请：POSTED → TERM_REVIEW → CANCELLED 或 POSTED
补录：BACKFILL_REVIEW → DRAFT 确认链；执行失败：EXEC_FAILED（不落半账）
"""

from django.contrib.postgres.indexes import GinIndex
from django.db import models

from plugins_runtime import ops as effect_ops


class Contract(models.Model):
    class Status(models.TextChoices):
        BACKFILL_REVIEW = 'BACKFILL_REVIEW', '补录审核中'
        DRAFT = 'DRAFT', '草稿'
        PENDING_PARTY = 'PENDING_PARTY', '待参与方确认'
        PENDING_EXEC = 'PENDING_EXEC', '待执行'
        EXECUTED = 'EXECUTED', '已执行'
        POSTED = 'POSTED', '已落账'
        MOD_APPLYING = 'MOD_APPLYING', '修改申请中'
        MOD_EDITING = 'MOD_EDITING', '修改中'
        MOD_REVIEWING = 'MOD_REVIEWING', '修改内容待审核'
        MOD_SIGNING = 'MOD_SIGNING', '修改待重新签署'
        TERM_REVIEW = 'TERM_REVIEW', '终止待审核'
        EXEC_FAILED = 'EXEC_FAILED', '执行失败'
        CANCELLED = 'CANCELLED', '已取消'

    contract_type_key = models.CharField('合同类型', max_length=64)
    plugin_version = models.CharField('插件版本', max_length=32, blank=True)
    name = models.CharField('合同名称', max_length=200, blank=True)
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.DRAFT)
    pending_party_index = models.PositiveSmallIntegerField('当前待确认参与方序号', default=0)
    parties = models.JSONField(
        '参与方', default=list, blank=True,
        # [{"role": "buyer", "companyId": 1, "confirmOrder": 0, "confirmAt": null}, ...]
    )
    inputs = models.JSONField('合同输入', default=dict, blank=True)
    unified_number = models.CharField('统一编号', max_length=64, blank=True)  # 比赛代码-FY财年-5位流水号
    numbered_at = models.DateTimeField('编号时间', null=True, blank=True)
    executed_at = models.DateTimeField('执行时间', null=True, blank=True)
    posted_at = models.DateTimeField('落账时间', null=True, blank=True)
    round_no = models.PositiveIntegerField('落账轮次', default=0)  # 每次修改 +1
    is_backfill = models.BooleanField('补录合同', default=False)
    backfill_sync_tracked = models.BooleanField('补录当前值同步已启用追踪', default=False)
    # 比赛包重导入去重：同一条合同（类型+名称+参与方+输入）的指纹，已存在则跳过
    import_fingerprint = models.CharField(
        '导入指纹（重导入去重）', max_length=64, blank=True, db_index=True,
    )
    fiscal_year = models.ForeignKey(
        'fiscal.FiscalYear', verbose_name='所属财年', null=True, blank=True,
        on_delete=models.PROTECT, related_name='contracts',
    )
    created_by = models.BigIntegerField('创建人（全局库用户 ID）')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)
    deleted_at = models.DateTimeField('删除时间', null=True, blank=True)
    cancelled_at = models.DateTimeField('终止时间', null=True, blank=True)
    cancelled_by_username = models.CharField('终止人', max_length=150, blank=True)
    cancel_reason = models.CharField('终止原因', max_length=200, blank=True)
    overdue_notified_at = models.DateTimeField('超时催办时间', null=True, blank=True)

    class Meta:
        verbose_name = '合同'
        verbose_name_plural = '合同'
        ordering = ['-created_at']
        indexes = [
            # 增量同步（按 updated_at 拉取变更）+ 状态列表组合查询
            models.Index(fields=['updated_at'], name='idx_contract_updated_at'),
            models.Index(fields=['status', 'updated_at'], name='idx_contract_status_updated'),
            # 可见性过滤（JSONB containment：parties @> [{"companyId": N}]），2000+ 合同必备
            GinIndex(fields=['parties'], name='idx_contract_parties_gin',
                     opclasses=['jsonb_path_ops']),
        ]
        constraints = [
            # 统一编号在同一比赛内必须唯一（空串 = 还没编号，允许多张草稿共存）
            models.UniqueConstraint(
                fields=['unified_number'],
                condition=~models.Q(unified_number=''),
                name='uniq_contract_unified_number',
            ),
        ]

    @property
    def action_version(self):
        """锁内校验的单次操作版本，重新提交同一申请也会更新。"""
        parts = [self.pk, self.status, self.round_no, self.updated_at.isoformat()]
        if self.status == self.Status.PENDING_PARTY:
            parties = sorted(self.parties, key=lambda p: p.get('confirmOrder', 0))
            index = self.pending_party_index
            if index < len(parties):
                party = parties[index]
                parts.extend([index, party.get('role'), party.get('companyId')])
        elif self.status in (self.Status.MOD_APPLYING, self.Status.MOD_REVIEWING,
                             self.Status.MOD_SIGNING, self.Status.TERM_REVIEW):
            mod = self.mod_requests.filter(status__in=['APPLYING', 'SUBMITTED', 'SIGNING']).order_by('-pk').first()
            if mod:
                parts.extend([mod.pk, mod.status, mod.updated_at.isoformat()])
        return ':'.join(map(str, parts))

    def __str__(self):
        return f'{self.unified_number or self.contract_type_key} [{self.status}]'


class ContractVersion(models.Model):
    """按生效轮次留存合同正文。历史合同首次变更前补存仍可核实的当前版本。"""
    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='versions')
    round_no = models.PositiveIntegerField()
    name = models.CharField(max_length=200)
    plugin_version = models.CharField(max_length=32, blank=True)
    inputs = models.JSONField(default=dict)
    parties = models.JSONField(default=list)
    posted_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['-round_no']
        constraints = [
            models.UniqueConstraint(fields=['contract', 'round_no'], name='uniq_contract_version_round'),
        ]


class ContractConfirmation(models.Model):
    """逐方确认链记录：谁在什么时候点击了确认。"""

    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='confirmations')
    modification = models.ForeignKey('ContractModRequest', null=True, on_delete=models.CASCADE)
    party_role = models.CharField('参与方角色', max_length=64)
    company = models.ForeignKey('companies.Company', on_delete=models.PROTECT, null=True, blank=True)
    confirmed_by = models.BigIntegerField('确认人（全局库用户 ID）')
    confirmed_by_username = models.CharField('确认人用户名', max_length=150, blank=True)
    confirmed_at = models.DateTimeField('确认时间')
    device_snapshot = models.JSONField('设备快照', default=dict, blank=True)
    ip = models.GenericIPAddressField('IP', null=True, blank=True)
    trace_id = models.CharField('请求关联 ID', max_length=64, blank=True)

    class Meta:
        verbose_name = '合同确认'
        verbose_name_plural = '合同确认'
        ordering = ['confirmed_at']


class ContractModRequest(models.Model):
    """修改流程（状态机 T6–T9）。"""

    class Status(models.TextChoices):
        APPLYING = 'APPLYING', '申请中'
        EDITING = 'EDITING', '修改中'
        SUBMITTED = 'SUBMITTED', '修改内容待审核'
        SIGNING = 'SIGNING', '重新签署中'
        APPROVED = 'APPROVED', '已完成'
        REJECTED = 'REJECTED', '已驳回'
        CANCELLED = 'CANCELLED', '已取消'

    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='mod_requests')
    is_termination = models.BooleanField(default=False)
    requested_by = models.BigIntegerField('申请人（任意一方，全局库用户 ID）')
    requested_by_username = models.CharField('申请人用户名', max_length=150, blank=True)
    reason = models.TextField('申请理由')  # 必填（T6 守卫）
    status = models.CharField('状态', max_length=16, choices=Status.choices, default=Status.APPLYING)
    reviewed_by = models.BigIntegerField('审核人（超级管理员，全局库用户 ID）', null=True, blank=True)
    reviewed_at = models.DateTimeField('申请审核时间', null=True, blank=True)
    review_note = models.TextField('审核意见', blank=True)
    # 修改内容审批：申请方先提交最终输入/参与方，超级管理员审核且新版全部签署后才回滚并重新落账
    proposed_inputs = models.JSONField('拟修改输入', null=True, blank=True)
    proposed_parties = models.JSONField('拟修改参与方', null=True, blank=True)
    submitted_at = models.DateTimeField('修改内容提交时间', null=True, blank=True)
    submitted_by = models.BigIntegerField('提交人（全局库用户 ID）', null=True, blank=True)
    submitted_by_username = models.CharField('提交人用户名', max_length=150, blank=True)
    content_reviewed_by = models.BigIntegerField(
        '内容审核人（超级管理员，全局库用户 ID）', null=True, blank=True)
    content_reviewed_by_username = models.CharField('内容审核人用户名', max_length=150, blank=True)
    content_reviewed_at = models.DateTimeField('内容审核时间', null=True, blank=True)
    content_review_note = models.TextField('内容审核意见', blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '合同修改申请'
        verbose_name_plural = '合同修改申请'
        ordering = ['-created_at']


class ContractFieldEffect(models.Model):
    """不可变落账审计：回滚 = 逆序重放；修改合同时 ``round_no`` +1 开新一轮。"""

    # 算子词表唯一事实源：plugins_runtime.ops（api 校验 / 引擎计算 / 账本重演 / 中文名）
    class Op(models.TextChoices):
        ADD = effect_ops.ADD, effect_ops.label(effect_ops.ADD)
        SUB = effect_ops.SUB, effect_ops.label(effect_ops.SUB)
        SET = effect_ops.SET, effect_ops.label(effect_ops.SET)

    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='effects')
    company = models.ForeignKey('companies.Company', on_delete=models.PROTECT, related_name='field_effects')
    region = models.ForeignKey(
        'regions.Region', verbose_name='区域（区域字段效果）', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='field_effects')
    field_key = models.CharField('字段键', max_length=64)
    op = models.CharField('操作', max_length=8, choices=Op.choices)
    value_raw = models.JSONField('效果值', null=True, blank=True)
    before_raw = models.JSONField('变更前值', null=True, blank=True)
    after_raw = models.JSONField('变更后值', null=True, blank=True)
    round_no = models.PositiveIntegerField('轮次', default=0)
    definition_snapshot = models.JSONField(
        '落账时字段定义快照', default=dict, blank=True,
        help_text='落账时的字段表归属、定时器开关、类型、公式等快照，供回滚与补录同步按当时口径执行。',
    )
    backfill_sync_expected = models.BooleanField(
        '补录需同步当前值', default=False,
        help_text='落账时是否应写入当前值同步记录；用于强校验补录同步记录完整性。',
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '合同字段效果'
        verbose_name_plural = '合同字段效果'
        ordering = ['round_no', 'created_at']
        indexes = [models.Index(fields=['contract', 'round_no'])]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError('合同字段效果不可变（禁止更新）')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('合同字段效果不可变（禁止删除）')


class ContractBackfillSync(models.Model):
    """补录效果同步到当前值/当前财年的独立记录，用于可校验的回滚。"""

    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, related_name='backfill_syncs')
    effect = models.OneToOneField(
        ContractFieldEffect, on_delete=models.CASCADE,
        related_name='backfill_sync',
    )
    fiscal_year = models.ForeignKey(
        'fiscal.FiscalYear', verbose_name='同步目标财年', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='contract_backfill_syncs',
    )
    before_raw = models.JSONField('同步前当前值', null=True, blank=True)
    after_raw = models.JSONField('同步后当前值', null=True, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '合同补录同步记录'
        verbose_name_plural = '合同补录同步记录'
        ordering = ['id']
        indexes = [models.Index(fields=['contract', 'effect'])]


class ContractRollback(models.Model):
    """合同回滚操作记录：按合同+轮次+范围幂等，已完成则拒绝重复回滚。"""

    class Scope(models.TextChoices):
        ROUND = 'ROUND', '轮次效果'
        BACKFILL_SYNC = 'BACKFILL_SYNC', '补录同步'

    class Status(models.TextChoices):
        COMPLETED = 'COMPLETED', '已完成'

    contract = models.ForeignKey(
        Contract, on_delete=models.CASCADE, related_name='rollbacks')
    round_no = models.PositiveIntegerField('轮次', default=0)
    scope = models.CharField('回滚范围', max_length=16, choices=Scope.choices)
    status = models.CharField(
        '状态', max_length=16, choices=Status.choices, default=Status.COMPLETED)
    operator_id = models.BigIntegerField('操作者（全局库用户 ID）', null=True, blank=True)
    operator_username = models.CharField('操作者用户名', max_length=150, blank=True)
    created_at = models.DateTimeField('回滚时间', auto_now_add=True)

    class Meta:
        verbose_name = '合同回滚记录'
        verbose_name_plural = '合同回滚记录'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['contract', 'round_no', 'scope'],
                name='uniq_contract_rollback_round_scope',
            ),
        ]


class NumberSequence(models.Model):
    """统一编号流水：按 比赛+财年 分段发放（见 ``engine.generate_unified_number``）。"""

    key = models.CharField('序列键（前缀-比赛代码-财年）', max_length=64, unique=True)
    last_value = models.PositiveIntegerField('当前流水', default=0)

    class Meta:
        verbose_name = '合同编号序列'
        verbose_name_plural = '合同编号序列'


class ContractCheck(models.Model):
    """检查记录：落库留痕，修改后可按轮次回看当时的检查内容。"""

    class Checkpoint(models.TextChoices):
        CREATE = 'CREATE', '创建合同检查'
        SUBMIT = 'SUBMIT', '提交草稿检查'
        RECHECK = 'RECHECK', '落账前再次检查'
        MODIFY = 'MODIFY', '修改后新检查'
        BACKFILL = 'BACKFILL', '补录基准检查'

    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='checks')
    round_no = models.PositiveIntegerField('所属轮次', default=0)
    checkpoint = models.CharField('检查点', max_length=16, choices=Checkpoint.choices)
    problems = models.JSONField('检查问题列表（空=通过）', default=list, blank=True)
    passed = models.BooleanField('通过', default=True)
    role_companies = models.JSONField(default=dict, blank=True)
    basis = models.JSONField(
        '检查依据快照（当时的字段值）', default=dict, blank=True,
        # {"buyer": {"cash": 1000}, ...} —— 重演时按账本链替换为重算值展示
    )
    checked_by = models.BigIntegerField('执行人（全局库用户 ID）', null=True, blank=True)
    checked_by_username = models.CharField('执行人用户名', max_length=150, blank=True)
    checked_at = models.DateTimeField('检查时间', auto_now_add=True)

    class Meta:
        verbose_name = '合同检查记录'
        verbose_name_plural = '合同检查记录'
        ordering = ['-checked_at']
        indexes = [models.Index(fields=['contract', 'round_no', 'checkpoint'])]
