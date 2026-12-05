"""Batch C (P0 role permission fix) — declare Batch C custom permissions for payroll. DRAFT, sandbox only."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payroll", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="payrollrun",
            options={
                "permissions": [
                    ("approve_payroll", "Can approve a payroll run for disbursement"),
                    ("mark_payroll_paid", "Can execute mark_paid after approval"),
                    ("post_payroll_accounting", "Can post a payroll run to accounting"),
                ]
            },
        ),
        migrations.AddField(
            model_name="payrollrun",
            name="paid_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.SET_NULL,
                related_name="paid_payroll_runs",
                to="accounts.user",
                help_text="User who executed mark_paid. " "Must differ from approved_by.",
            ),
        ),
    ]
