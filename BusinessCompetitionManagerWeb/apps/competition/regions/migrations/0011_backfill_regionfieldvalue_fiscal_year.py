from django.db import migrations


def backfill_region_value_fiscal_year(apps, schema_editor):
    """存量区域字段值按财年归档：历史年度取 CLOSE 快照，当前值迁入进行中/最新财年。"""
    alias = schema_editor.connection.alias
    FiscalYear = apps.get_model('fiscal', 'FiscalYear')
    FiscalFieldSnapshot = apps.get_model('fiscal', 'FiscalFieldSnapshot')
    RegionFieldValue = apps.get_model('regions', 'RegionFieldValue')

    # 先按历史 CLOSE 快照补齐各财年的区域字段值，避免过去年度只剩无财年一行。
    snapshots = FiscalFieldSnapshot.objects.using(alias).filter(
        scope='REGION', stage='CLOSE').iterator()
    for snapshot in snapshots:
        if not snapshot.region_id or not snapshot.fiscal_year_id:
            continue
        RegionFieldValue.objects.using(alias).get_or_create(
            region_id=snapshot.region_id, field_key=snapshot.field_key,
            fiscal_year_id=snapshot.fiscal_year_id,
            defaults={'value': snapshot.value, 'version': 1},
        )

    fiscal_year = (
        FiscalYear.objects.using(alias).filter(status='OPEN')
        .order_by('-year').first()
        or FiscalYear.objects.using(alias).order_by('-year').first()
    )
    if fiscal_year is None:
        return
    for row in RegionFieldValue.objects.using(alias).filter(
            fiscal_year__isnull=True).iterator():
        duplicate = RegionFieldValue.objects.using(alias).filter(
            region_id=row.region_id, field_key=row.field_key,
            fiscal_year_id=fiscal_year.id).exists()
        if duplicate:
            row.delete(using=alias)
        else:
            row.fiscal_year_id = fiscal_year.id
            row.save(using=alias, update_fields=['fiscal_year'])


class Migration(migrations.Migration):

    dependencies = [
        ('regions', '0010_remove_regionfieldvalue_uniq_region_field_value_and_more'),
    ]

    operations = [
        migrations.RunPython(
            backfill_region_value_fiscal_year, migrations.RunPython.noop),
    ]
