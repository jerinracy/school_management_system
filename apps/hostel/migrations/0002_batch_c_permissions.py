"""Batch C (P0 role permission fix) — declare Batch C custom permissions for hostel. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("hostel", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='hostel',
            options={
                "permissions": [
                    ("warden_hostel", "Can act as hostel warden"),
                ]
            },
        ),
    ]
