"""Read-only audit of all-three role violators (Batch C §6, D4).

Usage:
    python manage.py audit_role_triples

Lists every user whose effective roles ({user_type} ∪ {Role codes})
contain all three of {superadmin, admin, teacher}, with their roles
and last login. GRANDFATHERED: this command changes nothing — a human
(Super Admin / TINA) decides per user whether to remove one role (via
the remove-role endpoint, recorded in the audit log) or keep it with a
written exception.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.accounts.models import User
from apps.accounts.services.roles import FORBIDDEN_TRIPLE, effective_role_set


class Command(BaseCommand):
    help = "List users holding all three of superadmin + admin + teacher (read-only)."

    def handle(self, *args, **options):
        found = 0
        for user in User.objects.prefetch_related("user_roles__role").order_by("username"):
            roles = effective_role_set(user)
            if FORBIDDEN_TRIPLE <= roles:
                found += 1
                self.stdout.write(
                    f"{user.username} (id={user.id}, user_type={user.user_type}, "
                    f"last_login={user.last_login}) roles={sorted(roles)}"
                )
        if found == 0:
            self.stdout.write(self.style.SUCCESS("No triple-role violators found."))
        else:
            self.stdout.write(
                self.style.WARNING(
                    f"{found} user(s) hold all three roles. Grandfathered — "
                    "resolve per user; new assignments creating a triple are rejected."
                )
            )
