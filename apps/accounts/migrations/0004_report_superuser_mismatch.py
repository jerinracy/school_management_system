"""Batch C — REPORT-ONLY migration: is_superuser vs user_type mismatch.

Lists every user where ``is_superuser != (user_type == "superadmin")``
and prints them during ``migrate``. It changes NOTHING — flags are
never silently flipped (design §2.3.2). Fix provisioning for the
listed users (or run the audit_permissions command for the full
picture); do not edit this migration to flip flags.
"""

from django.db import migrations


def report_mismatches(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    mismatches = [
        u for u in User.objects.all()
        if bool(u.is_superuser) != (u.user_type == "superadmin")
    ]
    if not mismatches:
        print("Batch C audit: no is_superuser / user_type mismatches.")
        return
    print(f"Batch C audit: {len(mismatches)} user(s) with is_superuser != (user_type == 'superadmin'):")
    for u in mismatches:
        print(
            f"  {u.username} (id={u.id}) user_type={u.user_type} "
            f"is_superuser={u.is_superuser} is_staff={u.is_staff}"
        )
    print("  -> Fix via provisioning (assign_role / create_portal_user_for_staff); flags were NOT changed.")


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_seed_system_roles"),
    ]

    operations = [
        migrations.RunPython(report_mismatches, noop),
    ]
