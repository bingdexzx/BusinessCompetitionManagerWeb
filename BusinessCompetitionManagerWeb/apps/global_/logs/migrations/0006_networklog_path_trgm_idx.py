"""网络日志 path 模糊搜索（icontains）走 pg_trgm GIN 表达式索引。

Django 的 ``path__icontains`` 生成 ``UPPER(path::text) LIKE UPPER('%x%')``，普通 btree
无法服务（全分区扫描）；建 ``gin (upper(path::text) gin_trgm_ops)`` 表达式索引。
在分区父表上建索引会自动覆盖所有现有分区与后续新建分区。
``pg_trgm`` 是 trusted 扩展（PG13+），数据库 owner 即可 CREATE EXTENSION。
"""

from django.db import migrations

FORWARD_SQL = [
    'CREATE EXTENSION IF NOT EXISTS pg_trgm;',
    'CREATE INDEX IF NOT EXISTS logs_networ_path_trgm_idx '
    'ON logs_networklog USING gin (upper(path::text) gin_trgm_ops);',
]
# 反向只删索引，不删扩展（可能被其它查询复用）
REVERSE_SQL = [
    'DROP INDEX IF EXISTS logs_networ_path_trgm_idx;',
]


class Migration(migrations.Migration):

    dependencies = [
        ('logs', '0005_drop_redundant_networklog_indexes'),
    ]

    operations = [
        migrations.RunSQL(FORWARD_SQL, REVERSE_SQL),
    ]
