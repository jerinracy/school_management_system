"""Weekly superuser money-action report (Batch C §5.1).

Usage:
    python manage.py report_superuser_money_actions [--days 7]

Lists every money action performed by a super-admin in the window,
from the immutable AuditLog rows written by
``apps/accounts/money_actions.py`` (module fees/payroll/accounting,
metadata.is_super_admin=True). The report goes to TINA / Super Admin
review; it changes nothing. Schedule it weekly (cron) once Batch C
lands — e.g. ``0 9 * * MON``.

If the audit rows are absent (actions predating Batch C), the report
says so instead of inventing rows.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.audit.models import AuditLog


class Command(BaseCommand):
    help = "Weekly report of super-admin money actions (read-only)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7, help="Look-back window in days.")

    def handle(self, *args, **options):
        since = timezone.now() - timedelta(days=options["days"])
        rows = (
            AuditLog.objects.filter(
                created_at__gte=since,
                metadata__is_super_admin=True,
            )
            .order_by("created_at")
            .select_related("actor", "institution")
        )
        self.stdout.write(
            f"Super-admin money actions, last {options['days']} day(s) "
            f"(since {since.date()}): {rows.count()}"
        )
        for row in rows:
            reason = (row.metadata or {}).get("money_reason", "")
            self.stdout.write(
                f"  {row.created_at:%Y-%m-%d %H:%M} {row.actor_username} "
                f"{row.module}.{row.action} {row.target_model}:{row.target_object_id} "
                f"reason={reason!r}"
            )
        if rows.count() == 0:
            self.stdout.write(
                "No super-admin money actions recorded in this window. "
                "(Rows only exist for actions taken after Batch C landed; "
                "an empty report before go-live is expected.)"
            )
