"""基础数据管理路由（通用接口约定见 views 模块 docstring）。"""

from django.urls import path

from apps.competition.basedata import dataschema_views as dm
from apps.competition.basedata import dynamic_compat as compat
from apps.competition.basedata import views

_compat_patterns = []
for _table in compat.COMPAT_TABLES:
    _compat_patterns.extend([
        path(f'competitions/<int:cid>/basedata/{_table}',
             compat.DynamicCompatListView.as_view(), {'table': _table}),
        path(f'competitions/<int:cid>/basedata/{_table}/<int:pk>',
             compat.DynamicCompatDetailView.as_view(), {'table': _table}),
    ])

urlpatterns = [
    # 地图配置/导入（具体路径必须先于通用 <str:table>，否则会被当成表名）
    path('competitions/<int:cid>/basedata/map-settings', views.MapSettingsView.as_view()),
    path('competitions/<int:cid>/basedata/map-layer', views.MapLayerGeometryView.as_view()),
    path('competitions/<int:cid>/basedata/map-import', views.MapImportView.as_view()),
    # 数据管理动态建模（只做目录数据；不涉及公司、合同、财年）
    path('competitions/<int:cid>/data-model/types', dm.DataModelTypeListView.as_view()),
    path('competitions/<int:cid>/data-model/types/<int:pk>',
         dm.DataModelTypeDetailView.as_view()),
    path('competitions/<int:cid>/data-model/types/<int:pk>/publish',
         dm.DataModelPublishView.as_view()),
    path('competitions/<int:cid>/data-model/types/<int:pk>/fields',
         dm.DataModelTypeFieldsView.as_view()),
    path('competitions/<int:cid>/data-model/types/<int:pk>/records',
         dm.DataModelRecordListView.as_view()),
    path('competitions/<int:cid>/data-model/types/<int:pk>/import',
         dm.DataModelImportView.as_view()),
    path('competitions/<int:cid>/data-model/fields/<int:pk>',
         dm.DataModelFieldDetailView.as_view()),
    path('competitions/<int:cid>/data-model/records/<int:pk>',
         dm.DataModelRecordDetailView.as_view()),
    path('competitions/<int:cid>/data-model/records/<int:pk>/links',
         dm.DataModelRecordLinksView.as_view()),
    path('competitions/<int:cid>/data-model/relations',
         dm.DataModelRelationTypeListView.as_view()),
    path('competitions/<int:cid>/data-model/relations/<int:pk>',
         dm.DataModelRelationTypeDetailView.as_view()),
    path('competitions/<int:cid>/data-model/relations/<int:pk>/links',
         dm.DataModelRelationTypeLinksView.as_view()),
    path('competitions/<int:cid>/data-model/links/<int:pk>',
         dm.DataModelLinkDetailView.as_view()),
    path('competitions/<int:cid>/data-model/config/export',
         dm.DataModelConfigExportView.as_view()),
    path('competitions/<int:cid>/data-model/config/import',
         dm.DataModelConfigImportView.as_view()),
    path('competitions/<int:cid>/data-model/data/export',
         dm.DataModelDataExportView.as_view()),
    path('competitions/<int:cid>/data-model/data/import',
         dm.DataModelDataImportView.as_view()),
    # 旧基础数据接口（只读）由动态类型数据组装，供工具箱、合同下拉继续使用
    *_compat_patterns,
    path('competitions/<int:cid>/basedata/<str:table>', views.BasedataTableView.as_view()),
    path('competitions/<int:cid>/basedata/<str:table>/<int:pk>', views.BasedataRowView.as_view()),
    path('competitions/<int:cid>/basedata/<str:table>/<int:pk>/impact',
         views.BasedataImpactView.as_view()),
]
