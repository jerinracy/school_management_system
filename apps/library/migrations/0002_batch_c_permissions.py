"""Batch C (P0 role permission fix) — declare Batch C custom permissions for library. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("library", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='bookissue',
            options={
                "permissions": [
                    ("issue_book", "Can issue books"),
                ]
            },
        ),
    ]
