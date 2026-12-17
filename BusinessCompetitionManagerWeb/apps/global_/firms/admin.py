from django.contrib import admin

from .models import Firm


@admin.register(Firm)
class FirmAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'region', 'created_at')
    search_fields = ('name', 'region')
