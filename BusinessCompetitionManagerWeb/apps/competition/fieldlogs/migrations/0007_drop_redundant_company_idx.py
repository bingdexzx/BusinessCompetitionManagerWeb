"""删除被复合索引最左前缀覆盖的单列 FK 索引（fieldlog.company_id）。"""

from django.db import migrations

DROP_SQL = 'DROP INDEX IF EXISTS fieldlogs_fieldlog_company_id_53d19a05;'
REVERSE_SQL = (
    'CREATE INDEX IF NOT EXISTS fieldlogs_fieldlog_company_id_53d19a05 '
    'ON fieldlogs_fieldlog (company_id);'
)


class Migration(migrations.Migration):

    dependencies = [
        ('fieldlogs', '0006_remove_fieldlog_fieldlogs_f_contrac_db3052_idx'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
