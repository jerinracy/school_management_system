"""Batch C (P0 role permission fix) — declare Batch C custom permissions for transport. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("transport", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='triplog',
            options={
                "permissions": [
                    ("drive_trip", "Can operate trips as driver"),
                ]
            },
        ),
    ]
