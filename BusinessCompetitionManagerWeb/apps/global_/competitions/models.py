"""比赛元数据与生命周期状态机。

详情页展示：图片、名称、主办商社、地点、人员安排。
"""

from django.conf import settings
from django.db import models


class Competition(models.Model):
    class Status(models.TextChoices):
        CREATED = 'CREATED', '已创建'
        PACKAGE_IMPORTED = 'PACKAGE_IMPORTED', '已导入比赛包'
        ENROLLING = 'ENROLLING', '报名中'
        RUNNING = 'RUNNING', '进行中'
        SETTLING = 'SETTLING', '结算中'
        CLOSED = 'CLOSED', '已结束'

    # 生命周期转移表：状态 → 允许的下一状态
    TRANSITIONS = {
        Status.CREATED: {Status.PACKAGE_IMPORTED},
        Status.PACKAGE_IMPORTED: {Status.ENROLLING},
        Status.ENROLLING: {Status.RUNNING},
        Status.RUNNING: {Status.SETTLING},
        Status.SETTLING: {Status.CLOSED},
    }

    name = models.CharField('比赛名称', max_length=120)
    code = models.CharField(
        '比赛代码（统一编号用，D13）', max_length=32, unique=True, blank=True,
    )
    cover_image = models.TextField('展示图片', blank=True)
    # 加入比赛时播放的纪念票：图片铺在票面左侧主票上
    ticket_image = models.TextField('纪念票图', blank=True)
    host_firms = models.ManyToManyField(
        'firms.Firm', verbose_name='主办商社', blank=True,
        related_name='hosted_competitions',
    )
    location = models.CharField('比赛地点', max_length=200, blank=True)
    staffing_info = models.TextField('人员安排信息', blank=True)
    # 仪表盘布局（比赛包 dashboard.json：样式文件 + 绑定产业字段值）
    dashboard_layout = models.JSONField('仪表盘布局', default=dict, blank=True)
    # 角色权限矩阵：{"PLAYER": ["view.contracts", ...], "ADMIN": [...]}；空 = 用默认值
    permissions = models.JSONField('角色权限矩阵', default=dict, blank=True)
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.CREATED)
    db_name = models.CharField('比赛库名', max_length=64, unique=True, blank=True)
    # 规则变更审批通过后进入冻结窗口：期间除审批接口外的比赛写请求返回 423
    rules_frozen = models.BooleanField('规则变更冻结中', default=False)
    rules_frozen_at = models.DateTimeField('冻结开始时间', null=True, blank=True)
    archived_at = models.DateTimeField('归档时间', null=True, blank=True)
    archived_dump = models.CharField('归档转储路径', max_length=500, blank=True, default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='创建人', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_competitions',
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '比赛'
        verbose_name_plural = '比赛'
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def can_transition_to(self, target) -> bool:
        return target in self.TRANSITIONS.get(self.Status(self.status), set())

    def transition_to(self, target):
        """推进生命周期；非法转移抛 ValueError。"""
        if target not in self.Status.values:
            raise ValueError(f'未知状态：{target}')
        if not self.can_transition_to(target):
            raise ValueError(f'不允许从 {self.status} 转移到 {target}')
        self.status = target
        self.save(update_fields=['status', 'updated_at'])


class StockAdvanceSchedule(models.Model):
    """每场比赛最多一个推进计划，next_at 为空表示已停止。"""

    competition = models.OneToOneField(Competition, primary_key=True, on_delete=models.CASCADE)
    interval_seconds = models.PositiveIntegerField(default=60)
    next_at = models.DateTimeField(null=True, db_index=True)
    expected_round = models.PositiveIntegerField(default=0)
    operator_id = models.BigIntegerField()
    last_error = models.CharField(max_length=240, blank=True)


class CompetitionStatusEvent(models.Model):
    """比赛状态变更审计（前进一步、回退、取消都留痕）。"""

    competition = models.ForeignKey(
        Competition, verbose_name='比赛', on_delete=models.CASCADE,
        related_name='status_events',
    )
    from_status = models.CharField('原状态', max_length=32, blank=True, default='')
    to_status = models.CharField('新状态', max_length=32)
    action = models.CharField('动作', max_length=16, default='TRANSITION')
    note = models.TextField('说明', blank=True, default='')
    actor_id = models.BigIntegerField('操作人（全局库用户 ID）', null=True, blank=True)
    actor_username = models.CharField('操作人用户名', max_length=150, blank=True)
    created_at = models.DateTimeField('时间', auto_now_add=True)

    class Meta:
        verbose_name = '比赛状态事件'
        verbose_name_plural = '比赛状态事件'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['competition', 'created_at'], name='comp_status_evt_idx')]
