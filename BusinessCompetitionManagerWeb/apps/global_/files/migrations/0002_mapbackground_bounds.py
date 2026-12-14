from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('files', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='mapbackground',
            name='bounds',
            field=models.JSONField(blank=True, null=True, verbose_name='地理范围'),
        ),
    ]
