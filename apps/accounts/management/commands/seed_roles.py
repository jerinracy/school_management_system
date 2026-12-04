"""Seed system roles per institution (Batch C Phase 2, D2).

Usage:
    python manage.py seed_roles [--institution <id>] [--dry-run]

For each institution, creates/updates the 13 system roles (code =
user_type value, is_system=True) with the permission sets from the
design §3 matrix (see apps/accounts/services/seed_roles.py). Reports
every hand-attached permission removed or kept, per institution per
role — existing Role.permissions rows are NEVER trusted.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.services.seed_roles import seed_system_roles
from apps.institutions.models import Institution


class Command(BaseCommand):
    help = "Seed system roles (superadmin..security) with Batch C permission sets."

    def add_arguments(self, parser):
        parser.add_argument("--institution", help="Institution UUID (default: all)")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without writing.",
        )

    def handle(self, *args, **options):
        institutions = Institution.objects.all()
        if options["institution"]:
            institutions = institutions.filter(id=options["institution"])
            if not institutions.exists():
                raise CommandError(f"No institution {options['institution']}")
        for institution in institutions:
            report = seed_system_roles(institution, dry_run=options["dry_run"])
            self.stdout.write(f"== {institution.name_en} ({institution.id}) ==")
            for code, detail in report["roles"].items():
                removed = detail["removed"]
                if removed:
                    self.stdout.write(
                        self.style.WARNING(
                            f"  {code}: REMOVED hand-attached: {removed}"
                        )
                    )
                self.stdout.write(
                    f"  {code}: +{len(detail['added'])} "
                    f"kept={len(detail['kept'])} removed={len(removed)}"
                )
            if options["dry_run"]:
                self.stdout.write("(dry run — nothing written)")
        self.stdout.write(self.style.SUCCESS("seed_roles done."))
