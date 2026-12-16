"""基础数据模型：表名/字段名/choices/Decimal(60,4)/约束照搬原结构。

多库适配：不建跨库外键（一个比赛一个库，归属由库决定），指向公司/用户一律 BigIntegerField 存 ID；
本 app 内部关联用外键；主表保留 created_at/updated_at 并建 idx_<table>_updated 索引，
供 delta 同步按 updated_at keyset 拉取。
"""

from django.db import models


class MapNodeType(models.Model):
    name = models.CharField('名称', max_length=128)
    description = models.TextField('描述', null=True, blank=True)
    color = models.CharField('颜色', max_length=32, null=True, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '地图节点类型'
        verbose_name_plural = '地图节点类型'
        db_table = 'map_node_types'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='uniq_map_node_types_name'),
        ]
        indexes = [
            models.Index(fields=['updated_at'], name='idx_map_node_types_updated'),
        ]

    def __str__(self):
        return self.name


class PathType(models.Model):
    name = models.CharField('名称', max_length=128)
    description = models.TextField('描述', null=True, blank=True)
    color = models.CharField('颜色', max_length=32, null=True, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '路径类型'
        verbose_name_plural = '路径类型'
        db_table = 'path_types'
        constraints = [
            models.UniqueConstraint(fields=['name'], name='uniq_path_types_name'),
        ]
        indexes = [
            models.Index(fields=['updated_at'], name='idx_path_types_updated'),
        ]

    def __str__(self):
        return self.name


class MapNode(models.Model):
    name = models.CharField('名称', max_length=128)
    region = models.CharField('所属区域', max_length=128, default="")
    # 所属城市（= 同名「城市点位」节点）；矿点读导入属性，其他设施按命名规律/就近城市归属
    city = models.CharField('所属城市', max_length=128, default="", blank=True)
    node_type = models.ForeignKey(
        MapNodeType,
        verbose_name='节点类型',
        on_delete=models.CASCADE,
        related_name='nodes',
    )
    x = models.FloatField('横坐标', default=0)
    y = models.FloatField('纵坐标', default=0)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '地图节点'
        verbose_name_plural = '地图节点'
        db_table = 'map_nodes'
        indexes = [
            models.Index(fields=['updated_at'], name='idx_map_nodes_updated'),
            # 按区域查节点名（区域总览 location 匹配）
            models.Index(fields=['region'], name='idx_map_nodes_region'),
        ]

    def __str__(self):
        return self.name


class MapEdge(models.Model):
    """地图边（db_table=map_edges）。

    同一对节点之间允许多条边（并行路段），也允许 from == to（回环）：
    路网打断后这些都是真实路面，不能因为它们共用端点就被合并或丢掉。
    """

    from_node = models.ForeignKey(
        MapNode,
        verbose_name='起点节点',
        on_delete=models.CASCADE,
        related_name='edges_from',
    )
    to_node = models.ForeignKey(
        MapNode,
        verbose_name='终点节点',
        on_delete=models.CASCADE,
        related_name='edges_to',
    )
    distance = models.FloatField('距离', default=0)
    path = models.JSONField('折线路径 [[lon,lat], ...]', default=list, blank=True)
    path_type = models.ForeignKey(
        PathType,
        verbose_name='路径类型',
        on_delete=models.CASCADE,
        related_name='edges',
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '地图边'
        verbose_name_plural = '地图边'
        db_table = 'map_edges'
        indexes = [
            models.Index(fields=['updated_at'], name='idx_map_edges_updated'),
        ]

    def __str__(self):
        return f"边#{self.id}"


class MapSettings(models.Model):
    """比赛地图配置（单例）：坐标模式 + 地理范围（QGIS 导入时写入）。

    PIXEL：map_nodes.x/y 为画布像素坐标；GEO：为经纬度（WGS84），前端按 bounds 等比投影渲染。

    ``layers_meta`` / ``region_names`` 是 ``layers`` / ``regions`` 的轻量派生摘要（KB 级）：
    地图页首屏与区域总览只读这两列，不把几 MB 的面几何 JSONB 整行读出解析。
    """

    MODE_PIXEL = 'PIXEL'
    MODE_GEO = 'GEO'
    MODE_CHOICES = [
        (MODE_PIXEL, '画布像素'),
        (MODE_GEO, '经纬度'),
    ]

    mode = models.CharField('坐标模式', max_length=8, choices=MODE_CHOICES, default=MODE_PIXEL)
    bounds = models.JSONField(
        '经纬度范围 [minLon,minLat,maxLon,maxLat]', default=list, blank=True,
    )
    regions = models.JSONField(
        '区域面（GeoJSON 环）', default=list, blank=True,
        # [{"name": "华东", "rings": [[[lon, lat], ...], ...]}, ...]
    )
    layers = models.JSONField(
        '多图层地图（面/装饰层）', default=list, blank=True,
        # [{"name": "北安省", "kind": "POLYGON", "role": "REGION",
        #   "color": "#...", "visible": true, "features": [...]}, ...]
    )
    layers_meta = models.JSONField(
        '图层元信息摘要（无 features）', default=list, blank=True,
    )
    region_names = models.JSONField(
        '区域名去重列表（来自 regions）', default=list, blank=True,
    )
    source = models.CharField('来源', max_length=32, blank=True, default='')
    imported_at = models.DateTimeField('导入时间', null=True, blank=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '地图配置'
        verbose_name_plural = '地图配置'
        db_table = 'map_settings'

    def __str__(self):
        return f'地图配置 [{self.mode}]'

    def save(self, *args, **kwargs):
        self.layers_meta = [map_layer_meta(layer) for layer in (self.layers or [])]
        self.region_names = map_region_names(self.regions)
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | {'layers_meta', 'region_names'}
        return super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        """单例（pk=1）：不存在则创建默认 PIXEL 配置。"""
        instance, _created = cls.objects.get_or_create(pk=1)
        return instance


def map_layer_meta(layer: dict) -> dict:
    """单个图层的轻量元信息（与 map-settings 接口口径一致，不含 features 几何）。"""
    if not isinstance(layer, dict):
        layer = {}
    return {
        'name': layer.get('name') or '',
        'kind': layer.get('kind') or 'POLYGON',
        'role': layer.get('role') or 'DECORATION',
        'color': layer.get('color') or '',
        'visible': bool(layer.get('visible', True)),
        'nodeTypeId': layer.get('nodeTypeId'),
        'pathTypeId': layer.get('pathTypeId'),
        'featureCount': len(layer.get('features') or []),
    }


def map_region_names(regions) -> list[str]:
    """regions 里出现过的区域名（去重、保持首次顺序、去空白）。"""
    names: list[str] = []
    for item in regions or []:
        if not isinstance(item, dict):
            continue
        name = item.get('name')
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return names


# ---------------------------------------------------------------- 动态数据建模
#
# 数据管理不再只依赖固定表：类型、字段、记录、关系都可以在运行时定义。
# 每个类型对应一张物理表，每个字段一列；dm_records 只保存全局记录身份。


class DataModelType(models.Model):
    """动态数据类型（相当于一张可配置的表）。"""

    class Source(models.TextChoices):
        CUSTOM = 'CUSTOM', '手动创建'
        LEGACY = 'LEGACY', '系统内置'

    key = models.CharField('类型键', max_length=64, unique=True)
    name = models.CharField('名称', max_length=100)
    description = models.TextField('说明', blank=True, default='')
    icon = models.CharField('图标', max_length=32, blank=True, default='')
    source = models.CharField(
        '来源', max_length=16, choices=Source.choices, default=Source.CUSTOM)
    schema_version = models.PositiveIntegerField('结构版本', default=0)
    published_at = models.DateTimeField('发布时间', null=True, blank=True)
    published_by = models.BigIntegerField('发布人（全局库用户 ID）', null=True, blank=True)
    is_active = models.BooleanField('启用', default=True)
    table_name = models.CharField('物理存储表名', max_length=63, blank=True, default='')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '动态数据类型'
        verbose_name_plural = '动态数据类型'
        db_table = 'dm_types'
        ordering = ['id']

    def __str__(self):
        return f'{self.name} ({self.key})'


class DataModelField(models.Model):
    """动态类型的字段定义。"""

    class FieldType(models.TextChoices):
        TEXT = 'TEXT', '文本'
        NUMBER = 'NUMBER', '数值'
        INTEGER = 'INTEGER', '整数'
        BOOLEAN = 'BOOLEAN', '布尔'
        DATE = 'DATE', '日期'
        DATETIME = 'DATETIME', '日期时间'
        ENUM = 'ENUM', '枚举'
        LIST = 'LIST', '列表'
        JSON = 'JSON', 'JSON'

    type = models.ForeignKey(
        DataModelType, verbose_name='数据类型', on_delete=models.CASCADE,
        related_name='fields')
    key = models.CharField('字段键', max_length=64)
    column_name = models.CharField('物理存储列名', max_length=63, blank=True, default='')
    name = models.CharField('字段名', max_length=100)
    field_type = models.CharField(
        '字段类型', max_length=16, choices=FieldType.choices, default=FieldType.TEXT)
    unit = models.CharField('单位', max_length=32, blank=True, default='')
    required = models.BooleanField('必填', default=False)
    is_unique = models.BooleanField('唯一', default=False)
    default_value = models.JSONField('默认值', null=True, blank=True)
    options = models.JSONField('枚举选项', default=list, blank=True)
    description = models.TextField('说明', blank=True, default='')
    sort_order = models.PositiveIntegerField('排序', default=0)
    is_active = models.BooleanField('启用', default=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '动态字段'
        verbose_name_plural = '动态字段'
        db_table = 'dm_fields'
        ordering = ['sort_order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['type', 'key'], name='uniq_dm_field_key'),
        ]

    def __str__(self):
        return f'{self.type.key}.{self.key}'


class DataModelRecord(models.Model):
    """动态记录的全局身份索引。

    字段值保存在该类型自己的物理表里（DataModelType.table_name；一个字段一列），
    这里只保留跨类型 API/关系需要的全局 ID 与系统列。``record.data`` 是查物理表的
    兼容属性，不再有 JSONB 数据列。
    """

    type = models.ForeignKey(
        DataModelType, verbose_name='数据类型', on_delete=models.CASCADE,
        related_name='records')
    code = models.CharField('编码', max_length=128, blank=True, default='')
    name = models.CharField('名称', max_length=200, blank=True, default='')
    schema_version = models.PositiveIntegerField('写入时结构版本', default=0)
    created_by = models.BigIntegerField('创建人（全局库用户 ID）', null=True, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '动态数据记录'
        verbose_name_plural = '动态数据记录'
        db_table = 'dm_records'
        ordering = ['-updated_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['type', 'code'],
                condition=~models.Q(code=''),
                name='uniq_dm_record_code',
            ),
        ]

    def __str__(self):
        return f'{self.type.key}#{self.pk}'

    @property
    def data(self) -> dict:
        """字段值（从该类型的物理列读取，按需缓存）。"""
        if not hasattr(self, '_dm_data_cache'):
            from .dataschema_storage import attach_record_data

            attach_record_data([self])
        return self._dm_data_cache

    def refresh_from_db(self, *args, **kwargs):
        self.__dict__.pop('_dm_data_cache', None)
        return super().refresh_from_db(*args, **kwargs)


class DataModelObject(models.Model):
    """统一关联对象：动态记录以及将来的内置对象（地图节点等）都从这里取对象 ID。"""

    class Kind(models.TextChoices):
        RECORD = 'record', '动态记录'
        MAP_NODE = 'map_node', '地图节点'
        MAP_NODE_TYPE = 'map_node_type', '地图节点类型'
        PATH_TYPE = 'path_type', '路径类型'
        MAP_EDGE = 'map_edge', '地图边'

    kind = models.CharField('对象种类', max_length=32, choices=Kind.choices)
    ref_id = models.BigIntegerField('对象 ID')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '数据对象'
        verbose_name_plural = '数据对象'
        db_table = 'dm_objects'
        constraints = [
            models.UniqueConstraint(fields=['kind', 'ref_id'], name='uniq_dm_object'),
        ]

    def __str__(self):
        return f'{self.kind}#{self.ref_id}'


class DataModelRelationType(models.Model):
    """关系定义：从哪些类型到哪些类型、基数、关系自身有哪些字段。"""

    class Cardinality(models.TextChoices):
        ONE_TO_ONE = 'one_to_one', '一对一'
        ONE_TO_MANY = 'one_to_many', '一对多'
        MANY_TO_ONE = 'many_to_one', '多对一'
        MANY_TO_MANY = 'many_to_many', '多对多'

    key = models.CharField('关系键', max_length=100, unique=True)
    name = models.CharField('关系名称', max_length=120)
    from_type_key = models.CharField('来源类型键', max_length=64)
    to_type_key = models.CharField('目标类型键', max_length=64)
    cardinality = models.CharField(
        '基数', max_length=16, choices=Cardinality.choices,
        default=Cardinality.MANY_TO_MANY)
    attrs_schema = models.JSONField('关系属性定义', default=list, blank=True)
    description = models.TextField('说明', blank=True, default='')
    is_active = models.BooleanField('启用', default=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '关系定义'
        verbose_name_plural = '关系定义'
        db_table = 'dm_relation_types'
        ordering = ['id']

    def __str__(self):
        return f'{self.key} ({self.from_type_key} -> {self.to_type_key})'


class DataModelRelation(models.Model):
    """关系实例。关系两端用 DataModelObject，方便以后接入地图节点等内置对象。"""

    relation_type = models.ForeignKey(
        DataModelRelationType, verbose_name='关系定义', on_delete=models.CASCADE,
        related_name='relations')
    from_object = models.ForeignKey(
        DataModelObject, verbose_name='来源对象', on_delete=models.CASCADE,
        related_name='outgoing_relations')
    to_object = models.ForeignKey(
        DataModelObject, verbose_name='目标对象', on_delete=models.CASCADE,
        related_name='incoming_relations')
    attrs = models.JSONField('关系属性值', default=dict, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '关系实例'
        verbose_name_plural = '关系实例'
        db_table = 'dm_relations'
        constraints = [
            models.UniqueConstraint(
                fields=['relation_type', 'from_object', 'to_object'],
                name='uniq_dm_relation_link',
            ),
        ]

    def __str__(self):
        return f'{self.relation_type_id}:{self.from_object_id}->{self.to_object_id}'


class DataModelSchemaVersion(models.Model):
    """每次发布时保存结构快照，便于回看规则版本。"""

    type = models.ForeignKey(
        DataModelType, verbose_name='数据类型', on_delete=models.CASCADE,
        related_name='versions')
    version = models.PositiveIntegerField('版本')
    schema = models.JSONField('结构快照', default=dict, blank=True)
    published_by = models.BigIntegerField('发布人（全局库用户 ID）', null=True, blank=True)
    published_by_username = models.CharField('发布人用户名', max_length=150, blank=True, default='')
    published_at = models.DateTimeField('发布时间', auto_now_add=True)

    class Meta:
        verbose_name = '数据结构版本'
        verbose_name_plural = '数据结构版本'
        db_table = 'dm_schema_versions'
        ordering = ['-version']
        constraints = [
            models.UniqueConstraint(
                fields=['type', 'version'], name='uniq_dm_schema_version'),
        ]

    def __str__(self):
        return f'{self.type.key}@v{self.version}'
