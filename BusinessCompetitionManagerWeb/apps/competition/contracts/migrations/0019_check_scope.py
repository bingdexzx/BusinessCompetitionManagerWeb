from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('contracts', '0018_contract_versions_and_reviews')]
    operations = [
        migrations.AddField(model_name='contractcheck', name='role_companies',
                            field=models.JSONField(default=dict, blank=True)),
    ]
