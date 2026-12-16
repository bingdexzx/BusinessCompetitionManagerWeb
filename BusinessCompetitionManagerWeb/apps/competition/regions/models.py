"""区域与消费者需求（比赛域）。

- Region：区域实体（地图节点 region 归属、区域总览卡片配置 overview_cards）；
- ConsumerDemand：按区域的消费者需求，变更后触发所在区域公司公式字段重算
  （公式可引用 `consumerDemand` 特殊键）；
- RegionField / RegionFieldValue：**区域字段**。字段定义挂在区域上，值按区域与财年存；
  公司「所在区域」包含该区域名时才能通过合同修改该值（超级管理员可手工改）。
  区域字段现在也按财年存值，空财年为历史兼容行。
"""

from django.db import models


class Region(models.Model):
    """区域（比赛级）。比赛库模型，随比赛库迁移生命周期。"""

    name = models.CharField('区域名称', max_length=128)
    description = models.TextField('描述', blank=True, default='')
    # 总览卡片配置：[{id, displayName, companyId, industryFieldId, zone?}]；/overview-cards 写入时补出 industryFieldKey
    overview_cards = models.JSONField('总览卡片', default=list, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '区域'
        verbose_name_plural = '区域'
        db_table = 'regions'
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['name'], name='uniq_region_name'),
        ]

    def __str__(self):
        return self.name


class ConsumerDemand(models.Model):
    """消费者需求（比赛级，按区域）。

    product_name 冗余存储产品名：产品记录被删除后列表仍可展示与留痕。
    """

    region = models.ForeignKey(
        Region, verbose_name='区域', on_delete=models.CASCADE, related_name='demands')
    # 产品数据已迁入动态类型（basedata 动态类型 products）。
    # 这里不建跨模型外键，只保存动态记录的整数 ID，产品名继续冗余留痕。
    product_id = models.BigIntegerField('产品记录 ID', null=True, blank=True)
    product_name = models.CharField('产品名（冗余）', max_length=128, blank=True, default='')
    quantity = models.IntegerField('数量', default=0)
    note = models.TextField('备注', blank=True, default='')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '消费者需求'
        verbose_name_plural = '消费者需求'
        db_table = 'consumer_demands'
        ordering = ['-updated_at']
        indexes = [
            models.Index(fields=['region', 'updated_at']),
        ]

    def __str__(self):
        return f'{self.region_id}-{self.product_name}'


class RegionField(models.Model):
    """区域字段定义（**比赛级、由比赛包定义**，所有区域共用同一套字段）。

    公司「所在区域」包含该区域名时才允许通过合同修改该区域字段值。字段值按区域与
    财年存（RegionFieldValue），财年定时器作用于目标财年。
    """

    class FieldType(models.TextChoices):
        NUMBER = 'NUMBER', '数值'
        TEXT = 'TEXT', '文本'
        BOOL = 'BOOL', '布尔'
        DATE = 'DATE', '日期'

    class TimerTrigger(models.TextChoices):
        FY_START = 'FY_START', '财年开始'
        FY_END = 'FY_END', '财年结束'

    class TimerOp(models.TextChoices):
        SET = 'SET', '设置为'
        ADD = 'ADD', '增加'
        SUB = 'SUB', '减少'

    field_key = models.CharField('字段键', max_length=64, unique=True)
    name = models.CharField('字段名', max_length=100)
    field_type = models.CharField(
        '数据类型', max_length=16, choices=FieldType.choices, default=FieldType.NUMBER)
    default_value = models.JSONField('初始值', null=True, blank=True)
    formula = models.CharField('计算公式', max_length=500, blank=True, default='')
    visible = models.BooleanField('在区域总览展示', default=True)
    timer_enabled = models.BooleanField('财年定时器', default=False)
    timer_trigger = models.CharField(
        '定时器触发', max_length=16, choices=TimerTrigger.choices, blank=True)
    timer_op = models.CharField(
        '定时器操作', max_length=8, choices=TimerOp.choices, blank=True)
    timer_value = models.JSONField('定时器值', null=True, blank=True)
    timer_value_field = models.CharField('定时器引用字段', max_length=64, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '区域字段'
        verbose_name_plural = '区域字段'
        db_table = 'region_fields'
        ordering = ['id']

    def __str__(self):
        return self.field_key


class RegionFieldValue(models.Model):
    """区域字段值（按区域与财年存）。"""

    region = models.ForeignKey(
        Region, verbose_name='区域', on_delete=models.CASCADE, related_name='field_values')
    field_key = models.CharField('字段键', max_length=64)
    fiscal_year = models.ForeignKey(
        'fiscal.FiscalYear', verbose_name='财年', null=True, blank=True,
        on_delete=models.CASCADE, related_name='region_field_values',
    )
    value = models.JSONField('值', null=True, blank=True)
    version = models.BigIntegerField('版本（乐观锁）', default=0)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '区域字段值'
        verbose_name_plural = '区域字段值'
        db_table = 'region_field_values'
        ordering = ['region_id', 'field_key']
        constraints = [
            models.UniqueConstraint(
                fields=['region', 'field_key', 'fiscal_year'],
                name='uniq_region_field_value'),
        ]
