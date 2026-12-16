from django.contrib import admin

from .models import (
    DataModelField, DataModelRecord, DataModelRelation, DataModelRelationType,
    DataModelSchemaVersion, DataModelType, MapEdge, MapNode, MapNodeType,
    PathType, MapSettings,
)

admin.site.register([
    MapNodeType, PathType, MapNode, MapEdge, MapSettings,
])


class DynamicReadOnlyAdmin(admin.ModelAdmin):
    """动态元数据只能在数据建模/动态数据接口里维护（会同步物理表结构）。"""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


for _model in (
    DataModelType, DataModelField, DataModelRecord, DataModelRelationType,
    DataModelRelation, DataModelSchemaVersion,
):
    admin.site.register(_model, DynamicReadOnlyAdmin)
