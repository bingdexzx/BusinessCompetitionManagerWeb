"""去掉网络日志分区上从未命中 / 被复合索引最左前缀覆盖的 3 个索引。

- trace_id varchar_pattern_ops（``*_like``）：代码只有 ``trace_id=`` 精确查询，无前缀 LIKE；
- user_id / device_id 单列：被 (user_id, occurred_at) / (device_id, occurred_at)
  复合索引最左前缀覆盖（0 次扫描）。
在分区父表上 DROP INDEX，子分区索引随之自动删除（现网可回收约 42MB，并降低写入放大）。
"""

from django.db import migrations

DROP_SQL = [
    'DROP INDEX IF EXISTS logs_networklog_trace_id_7da5481f_like;',
    'DROP INDEX IF EXISTS logs_networklog_user_id_66f8a848;',
    'DROP INDEX IF EXISTS logs_networklog_device_id_da408db4;',
]
# 反向：按 0003 定义重建（父表建索引会自动在现有分区上创建子索引）
REVERSE_SQL = [
    'CREATE INDEX IF NOT EXISTS logs_networklog_trace_id_7da5481f_like '
    'ON logs_networklog (trace_id varchar_pattern_ops);',
    'CREATE INDEX IF NOT EXISTS logs_networklog_device_id_da408db4 '
    'ON logs_networklog (device_id);',
    'CREATE INDEX IF NOT EXISTS logs_networklog_user_id_66f8a848 '
    'ON logs_networklog (user_id);',
]


class Migration(migrations.Migration):

    dependencies = [
        ('logs', '0004_networklog_logs_networ_occurred_idx'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
