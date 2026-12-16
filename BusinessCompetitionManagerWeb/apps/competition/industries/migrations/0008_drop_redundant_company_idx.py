"""删除被复合索引最左前缀覆盖的单列 FK 索引（companyfieldvalue.company_id）。

(company_id, field_key) 复合索引 + uniq_company_field_year 已能服务按 company_id 的查询。
"""

from django.db import migrations

DROP_SQL = 'DROP INDEX IF EXISTS industries_companyfieldvalue_company_id_a67a896e;'
REVERSE_SQL = (
    'CREATE INDEX IF NOT EXISTS industries_companyfieldvalue_company_id_a67a896e '
    'ON industries_companyfieldvalue (company_id);'
)


class Migration(migrations.Migration):

    dependencies = [
        ('industries', '0007_companyfieldvalue_idx_cfv_field_key'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
