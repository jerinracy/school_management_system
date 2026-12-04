"""Batch C (P0 role permission fix) — declare Batch C custom permissions for results. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='examresult',
            options={
                "permissions": [
                    ("calculate_results", "Can calculate results"),
            ("publish_results", "Can publish results"),
                ]
            },
        ),
    ]
