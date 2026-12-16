"""删除被复合索引最左前缀覆盖的单列 FK 索引（contractfreeze.company_id）。"""

from django.db import migrations

DROP_SQL = 'DROP INDEX IF EXISTS ledger_contractfreeze_company_id_893cb2c2;'
REVERSE_SQL = (
    'CREATE INDEX IF NOT EXISTS ledger_contractfreeze_company_id_893cb2c2 '
    'ON ledger_contractfreeze (company_id);'
)


class Migration(migrations.Migration):

    dependencies = [
        ('ledger', '0002_freeze_scope'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
