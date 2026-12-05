"""Batch C (P0 role permission fix) — declare Batch C custom permissions for exams. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0002_seed_standard_exam_types"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="markentry",
            options={
                "permissions": [
                    ("enter_marks", "Can enter marks"),
                    ("lock_marks", "Can lock marks"),
                ]
            },
        ),
    ]
