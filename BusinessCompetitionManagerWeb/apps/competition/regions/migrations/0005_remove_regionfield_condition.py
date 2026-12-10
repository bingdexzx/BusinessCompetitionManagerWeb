from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('regions', '0004_regionfield_formula'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='regionfield',
            name='condition',
        ),
    ]
