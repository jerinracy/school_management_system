"""Batch C (P0 role permission fix) — declare Batch C custom permissions for staff. DRAFT, sandbox only."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("staff", "0004_staff_branch"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="leaverequest",
            options={
                "permissions": [
                    ("apply_leave", "Can apply for leave"),
                    ("approve_leave", "Can approve leave requests"),
                ]
            },
        ),
        # D2: extend StaffType (HR-only) with the five missing values.
        migrations.AlterField(
            model_name="staff",
            name="staff_type",
            field=models.CharField(
                choices=[
                    ("superadmin", "Super Admin (সুপার অ্যাডমিন)"),
                    ("teacher", "Teacher (শিক্ষক)"),
                    ("admin", "Administrative Staff (প্রশাসনিক কর্মকর্তা)"),
                    ("head_teacher", "Head Teacher"),
                    ("assistant_head", "Assistant Head Teacher"),
                    ("accountant", "Accountant"),
                    ("librarian", "Librarian"),
                    ("clerk", "Clerk"),
                    ("support", "Support Staff (সহায়ক কর্মচারী)"),
                    ("driver", "Driver (চালক)"),
                    ("security", "Security (নিরাপত্তা কর্মী)"),
                    ("other", "Other (অন্যান্য)"),
                ],
                db_index=True,
                default="teacher",
                max_length=30,
            ),
        ),
    ]
