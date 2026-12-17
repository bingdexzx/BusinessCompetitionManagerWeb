"""更名桥接：User.school（旧库列 school_id）→ User.firm。

squashed 迁移只描述更名前的结构，存量库（已应用 accounts 0001~0005）才能整体认定
已应用；真正的换算在这里做，并按「列/表是否存在」幂等，兼容三类库：
旧结构库（school_id → firm_id）、全新库（补建 firm_id）、
以及更名提交后已建出 firm_id 的库（全部跳过）。
状态操作把模型收敛到当前 User.firm；原学校数据按约定清空重建。
"""

import django.db.models.deletion
from django.db import migrations, models

BRIDGE_SQL = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'accounts_user' AND column_name = 'school_id'
    ) THEN
        ALTER TABLE accounts_user DROP COLUMN school_id;
    END IF;
    IF to_regclass('schools_school') IS NOT NULL THEN
        DROP TABLE schools_school CASCADE;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'accounts_user' AND column_name = 'firm_id'
    ) THEN
        ALTER TABLE accounts_user ADD COLUMN firm_id bigint NULL;
        ALTER TABLE accounts_user
            ADD CONSTRAINT accounts_user_firm_id_fk_firms_firm_id
            FOREIGN KEY (firm_id) REFERENCES firms_firm(id)
            DEFERRABLE INITIALLY DEFERRED;
        CREATE INDEX accounts_user_firm_id_idx ON accounts_user (firm_id);
    END IF;
END $$;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_squashed_0006_user_firm'),
        ('firms', '0001_initial'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name='user',
                    name='firm',
                    field=models.ForeignKey(
                        blank=True, null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='users', to='firms.firm',
                        verbose_name='所在商社',
                    ),
                ),
            ],
            database_operations=[
                migrations.RunSQL(BRIDGE_SQL, reverse_sql=migrations.RunSQL.noop),
            ],
        ),
    ]
