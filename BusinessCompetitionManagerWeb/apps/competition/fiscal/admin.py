from django.contrib import admin

from .models import FiscalFieldSnapshot, FiscalYear, FiscalYearBackup


@admin.register(FiscalYear)
class FiscalYearAdmin(admin.ModelAdmin):
    list_display = ('id', 'year', 'status', 'opened_at', 'closed_at')


@admin.register(FiscalYearBackup)
class FiscalYearBackupAdmin(admin.ModelAdmin):
    list_display = ('id', 'fiscal_year', 'company', 'created_at')


@admin.register(FiscalFieldSnapshot)
class FiscalFieldSnapshotAdmin(admin.ModelAdmin):
    list_display = ('id', 'fiscal_year', 'stage', 'scope', 'company', 'region', 'field_key')
    list_filter = ('stage', 'scope', 'fiscal_year')
    search_fields = ('field_key',)
