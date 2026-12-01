from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('contracts', '0012_contract_overdue_notice'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='contractmodrequest',
            name='other_party_approvals',
        ),
    ]
