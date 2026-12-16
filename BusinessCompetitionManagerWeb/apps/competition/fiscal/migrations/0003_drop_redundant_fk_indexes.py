"""删除被复合索引最左前缀覆盖的单列 FK 索引（fiscal_fiscalfieldsnapshot.company/region）。"""

from django.db import migrations

DROP_SQL = """
DROP INDEX IF EXISTS fiscal_fiscalfieldsnapshot_company_id_53be650d;
DROP INDEX IF EXISTS fiscal_fiscalfieldsnapshot_region_id_576fc5cc;
"""
REVERSE_SQL = """
CREATE INDEX IF NOT EXISTS fiscal_fiscalfieldsnapshot_company_id_53be650d
    ON fiscal_fiscalfieldsnapshot (company_id);
CREATE INDEX IF NOT EXISTS fiscal_fiscalfieldsnapshot_region_id_576fc5cc
    ON fiscal_fiscalfieldsnapshot (region_id);
"""


class Migration(migrations.Migration):

    dependencies = [
        ('fiscal', '0002_fiscalfieldsnapshot'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
