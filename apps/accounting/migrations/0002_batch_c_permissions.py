"""Batch C (P0 role permission fix) — declare Batch C custom permissions for accounting. DRAFT, sandbox only."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0002_journalentry_void_reason_journalentry_voided_at_and_more"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="journalentry",
            options={
                "permissions": [
                    ("post_voucher", "Can post a voucher"),
                    ("void_voucher", "Can void a voucher"),
                    ("record_expense", "Can record a Make Payment / Expense"),
                    ("approve_expense", "Can approve a Make Payment / Expense"),
                ]
            },
        ),
        migrations.AlterModelOptions(
            name="cashbookclosing",
            options={
                "permissions": [
                    ("close_cashbook", "Can close the cashbook"),
                ]
            },
        ),
    ]
