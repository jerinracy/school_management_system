"""Batch C (P0 role permission fix) — declare Batch C custom permissions for accounts. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0002_backfill_superuser_institution"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="user",
            options={
                "permissions": [
                    ("manage_users", "Can manage users"),
                ]
            },
        ),
        migrations.AlterModelOptions(
            name="role",
            options={
                "permissions": [
                    ("manage_roles", "Can manage roles"),
                ]
            },
        ),
    ]
