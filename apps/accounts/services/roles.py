"""Role-assignment domain service (Batch C design §6) — the SINGLE place
that writes UserRole rows.

Rule: Super Admin + Teacher allowed, Admin + Teacher allowed, all three
forbidden. Effective roles = {user.user_type} ∪ {Role codes via UserRole}.
"Teacher" means Role code == "teacher" exactly (never name-contains).

All writers call this service: the assign-role endpoint,
UserCreateSerializer.create, create_portal_user_for_staff, and Django
admin (UserRoleAdmin.save_model delegates here). Backed by
UserRole.clean() (same check) so any future writer that calls
full_clean() gets it. A DB constraint cannot express a 3-way set rule.

Existing triple violators are GRANDFATHERED (D4): this service never
auto-strips. It only rejects assignments that would CREATE a triple;
use the read-only ``audit_role_triples`` command to list violators for
human resolution. Note UserRole.save() also calls full_clean(), so
re-saving an existing triple row is rejected too ("block on next save").
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

FORBIDDEN_TRIPLE = {"superadmin", "admin", "teacher"}


def effective_role_set(user: Any, extra_code: str | None = None) -> set[str]:
    """{user_type} ∪ {assigned Role codes} ∪ {extra_code if given}."""
    roles: set[str] = set()
    user_type = getattr(user, "user_type", None)
    if user_type:
        roles.add(str(user_type))
    try:
        roles.update(
            user.user_roles.values_list("role__code", flat=True).distinct()
        )
    except Exception:
        pass
    if extra_code:
        roles.add(str(extra_code))
    return roles


def would_create_triple(user: Any, role_code: str) -> bool:
    """True if assigning a role with this code would hold all three."""
    return FORBIDDEN_TRIPLE <= effective_role_set(user, extra_code=role_code)


def validate_role_assignment(user: Any, role_code: str) -> None:
    """Raise ValidationError if assigning this role code creates the triple."""
    if would_create_triple(user, role_code):
        raise ValidationError(
            "A user may hold Super Admin + Teacher, or Admin + Teacher, "
            "but not all three of Super Admin, Admin and Teacher at once. "
            f"Effective roles would be: {sorted(effective_role_set(user, extra_code=role_code))}."
        )


@transaction.atomic
def assign_role(user: Any, role: Any, branch: Any = None) -> tuple[Any, bool]:
    """Assign ``role`` to ``user`` (idempotent), enforcing the spec rule.

    Returns (UserRole, created). Raises ValidationError on a triple.
    """
    from apps.accounts.models import UserRole

    validate_role_assignment(user, role.code)
    user_role, created = UserRole.objects.get_or_create(
        user=user, role=role, branch=branch
    )
    return user_role, created


@transaction.atomic
def remove_role(user: Any, role: Any, branch: Any = None) -> bool:
    """Remove a role assignment. Removal can never create a triple, but
    it is routed through this service anyway so there is exactly one
    writer of UserRole rows. Returns True if a row was deleted."""
    from apps.accounts.models import UserRole

    deleted, _ = UserRole.objects.filter(user=user, role=role, branch=branch).delete()
    return deleted > 0
