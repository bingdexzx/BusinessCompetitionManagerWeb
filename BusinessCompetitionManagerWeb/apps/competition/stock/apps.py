"""股票应用配置（比赛库模型）。

app label 取 'stock'：多库路由 apps.competition.routing.COMPETITION_APPS 按 label 识别比赛域。
"""

from django.apps import AppConfig


class StockConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.competition.stock'
    label = 'stock'
    verbose_name = '股票'
