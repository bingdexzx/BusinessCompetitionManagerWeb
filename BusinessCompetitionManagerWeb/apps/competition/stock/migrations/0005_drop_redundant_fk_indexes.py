"""删除被唯一/复合索引最左前缀覆盖的单列 FK 索引（stock 三张表）。

- stock_candles.stock_id          → 被 uniq_stock_candle_stock_round(stock_id, round) 覆盖
- stock_orders.stock_id           → 被 idx_stock_orders_srs(stock_id, round, status) 覆盖
- stock_holdings.funds_account_id → 被 uniq_stock_holding_account_stock(funds_account_id, stock_id) 覆盖
"""

from django.db import migrations

DROP_SQL = """
DROP INDEX IF EXISTS stock_candles_stock_id_c1dd630e;
DROP INDEX IF EXISTS stock_orders_stock_id_aa2d98c9;
DROP INDEX IF EXISTS stock_holdings_funds_account_id_20840180;
"""
REVERSE_SQL = """
CREATE INDEX IF NOT EXISTS stock_candles_stock_id_c1dd630e ON stock_candles (stock_id);
CREATE INDEX IF NOT EXISTS stock_orders_stock_id_aa2d98c9 ON stock_orders (stock_id);
CREATE INDEX IF NOT EXISTS stock_holdings_funds_account_id_20840180
    ON stock_holdings (funds_account_id);
"""


class Migration(migrations.Migration):

    dependencies = [
        ('stock', '0004_remove_stock_company'),
    ]

    operations = [
        migrations.RunSQL(DROP_SQL, REVERSE_SQL),
    ]
