"""Pre-deploy permission audit (Batch C Phase 0) — READ-ONLY.

Usage:
    python manage.py audit_permissions [--json]

Runs the four audit queries from design §4 Phase 0 and saves the
output as the migration baseline BEFORE any grant changes:

1. All Role.permissions rows, per institution, per role code.
2. All users where is_superuser != (user_type == "superadmin").
3. All users whose effective roles contain {superadmin, admin, teacher}.
4. All UserRole rows whose Role holds no permissions at all.

Run this before the seed migration and keep the output: it answers
"who is being denied and for what" and is the evidence base for sizing
the role grants.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.accounts.models import Role, User, UserRole
from apps.accounts.services.roles import FORBIDDEN_TRIPLE, effective_role_set


class Command(BaseCommand):
    help = "Pre-deploy permission audit (read-only): role perms, superuser mismatches, triples, empty roles."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Emit JSON instead of text.")

    def handle(self, *args, **options):
        report: dict = {
            "role_permissions": [],
            "superuser_mismatches": [],
            "triple_violators": [],
            "empty_roles": [],
        }
        for role in Role.objects.select_related("institution").prefetch_related(
            "permissions__content_type"
        ).order_by("institution__name_en", "code"):
            perms = sorted(
                f"{p.content_type.app_label}.{p.codename}" for p in role.permissions.all()
            )
            report["role_permissions"].append(
                {
                    "institution": role.institution.name_en if role.institution else None,
                    "institution_id": str(role.institution_id),
                    "role_code": role.code,
                    "role_name": role.name,
                    "is_system": role.is_system,
                    "permissions": perms,
                }
            )
            if not perms:
                report["empty_roles"].append(
                    {
                        "institution_id": str(role.institution_id),
                        "role_code": role.code,
                        "role_id": str(role.id),
                    }
                )
        for user in User.objects.order_by("username"):
            if bool(user.is_superuser) != (user.user_type == "superadmin"):
                report["superuser_mismatches"].append(
                    {
                        "username": user.username,
                        "user_id": str(user.id),
                        "user_type": user.user_type,
                        "is_superuser": user.is_superuser,
                        "is_staff": user.is_staff,
                        "institution_id": str(user.institution_id) if user.institution_id else None,
                    }
                )
            if FORBIDDEN_TRIPLE <= effective_role_set(user):
                report["triple_violators"].append(
                    {
                        "username": user.username,
                        "user_id": str(user.id),
                        "effective_roles": sorted(effective_role_set(user)),
                        "last_login": user.last_login.isoformat() if user.last_login else None,
                    }
                )
        # UserRole rows pointing at a permission-less role.
        empty_role_ids = {r["role_id"] for r in report["empty_roles"]}
        for ur in UserRole.objects.filter(role_id__in=empty_role_ids).select_related(
            "user", "role"
        ):
            report.setdefault("user_roles_with_empty_role", []).append(
                {
                    "username": ur.user.username,
                    "user_id": str(ur.user_id),
                    "role_code": ur.role.code,
                    "institution_id": str(ur.role.institution_id),
                }
            )
        if options["json"]:
            self.stdout.write(json.dumps(report, indent=2, default=str))
            return
        self.stdout.write(f"Roles audited: {len(report['role_permissions'])}")
        self.stdout.write(f"Roles with NO permissions: {len(report['empty_roles'])}")
        for row in report["empty_roles"]:
            self.stdout.write(f"  EMPTY {row['institution_id']} {row['role_code']}")
        self.stdout.write(
            f"Superuser/user_type mismatches: {len(report['superuser_mismatches'])}"
        )
        for row in report["superuser_mismatches"]:
            self.stdout.write(
                f"  MISMATCH {row['username']} user_type={row['user_type']} "
                f"is_superuser={row['is_superuser']} is_staff={row['is_staff']}"
            )
        self.stdout.write(f"Triple violators: {len(report['triple_violators'])}")
        for row in report["triple_violators"]:
            self.stdout.write(f"  TRIPLE {row['username']} roles={row['effective_roles']}")
        self.stdout.write("Full per-role permission rows: re-run with --json.")
