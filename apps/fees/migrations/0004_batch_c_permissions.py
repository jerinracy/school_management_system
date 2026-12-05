"""Batch C (P0 role permission fix) — declare Batch C custom permissions for fees. DRAFT, sandbox only."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fees", "0003_payment_completed_at"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="payment",
            options={
                "permissions": [
                    ("collect_payment", "Can collect payment at counter / online initiate"),
                ]
            },
        ),
        migrations.AlterModelOptions(
            name="invoice",
            options={
                "permissions": [
                    ("generate_invoice", "Can generate / issue invoices"),
                ]
            },
        ),
        migrations.AlterModelOptions(
            name="studentwaiver",
            options={
                "permissions": [
                    ("approve_waiver", "Can approve / reject waivers"),
                ]
            },
        ),
        migrations.AlterModelOptions(
            name="refund",
            options={
                "permissions": [
                    ("refund_payment", "Can request / approve / process refunds"),
                ]
            },
        ),
        migrations.AddField(
            model_name="refund",
            name="processed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.SET_NULL,
                related_name="processed_refunds",
                to="accounts.user",
                help_text="User who executed (processed) the refund. "
                "Must differ from requested_by and approved_by.",
            ),
        ),
    ]
