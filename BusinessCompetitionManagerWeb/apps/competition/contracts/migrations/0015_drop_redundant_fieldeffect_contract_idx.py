"""删除被复合索引最左前缀覆盖的单列 FK 索引（contractfieldeffect.contract_id）。

``contracts_c_contrac_86291a_idx``（contract_id, round_no）已能服务按 contract_id 的查询，
单列索引只增加写入维护成本。
"""

from django.db import migrations

DROP_SQL = 'DROP INDEX IF EXISTS contracts_contractfieldeffect_contract_id_85520304;'
REVERSE_SQL = (
    'CREATE INDEX IF NOT EXISTS contracts_contractfieldeffect_contract_id_85520304 '
    'ON contracts_contractfieldeffect (contract_id);'
)


class Migration(migrations.Migration):

    dependencies = [
        ('contracts', '0014_contractmodrequest_content_review_note_and_more'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
