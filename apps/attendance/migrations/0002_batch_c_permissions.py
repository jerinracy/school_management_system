"""Batch C (P0 role permission fix) — declare Batch C custom permissions for attendance. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0003_studentleaverequest"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="periodattendance",
            options={
                "permissions": [
                    ("take_period_attendance", "Can take period attendance"),
                ]
            },
        ),
        migrations.AlterModelOptions(
            name="attendancecorrection",
            options={
                "permissions": [
                    ("approve_attendance_correction", "Can approve attendance corrections"),
                ]
            },
        ),
    ]
