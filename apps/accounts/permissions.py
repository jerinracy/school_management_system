"""Permissions framework: canonical registry + HasModulePermission.

P0 Batch C (2026-12-05) — DRAFT, sandbox only, builds on
``fix/p0-payment-blockers`` (51ac528d).

Why this file exists
--------------------
The pre-Batch-C ``HasModulePermission`` resolved a semantic key such as
``"fees.view"`` in two ways that could never succeed:

1. ``user.has_perm("fees.view")`` — Django codenames are always
   ``<action>_<model>`` (``view_payment``, ...); a bare codename ``"view"``
   does not exist.
2. ``role__permissions__codename == <short code>`` — the same invented
   short code (``"view"``, ``"collect_payment"``, ...) was looked up
   against real ``auth.Permission`` rows.

Only ``is_superuser`` and a teacher ``"view"`` hardcode ever passed.
This rewrite keeps the semantic ``"<module>.<verb>"`` vocabulary the
codebase, ``MeView`` and the frontend already use, but resolves every key
through ONE registry below to the real ``(app_label, codename)`` pairs
that exist as ``auth.Permission`` rows (Django CRUD codenames where they
fit, custom ``Meta.permissions`` entries where they do not — see the
Batch C migrations). ``HasModulePermission`` checks the full semantic
key, never the bare short code, for BOTH ``has_perm()`` and the Role
lookup.

Rules
-----
* A semantic key may map to several real codenames (a read set, e.g.
  ``fees.view``). The gate passes when the user holds ANY of them via
  ``has_perm()`` or a Role. (Per-model granularity inside a read set is
  enforced by queryset scoping in the views, not here.)
* Unknown semantic keys fail CLOSED (deny + audit log). There is no
  fallback to the old short-code behaviour.
* The teacher ``"view"`` wildcard and the ``name icontains "Teacher"``
  heuristic are DELETED. Teachers get explicit grants of real codenames
  via seeded roles, plus queryset scoping (see
  ``teacher_section_student_ids``).
* ``user_type``, ``StaffType`` and ``is_staff`` grant NOTHING here.
  ``Role`` + ``UserRole`` (plus the object-level rules in §2.4 of the
  design) is the only permission source, besides the ``is_superuser``
  bootstrap bypass (audited, see ``apps/accounts/money_actions.py``).
* ``fees.change`` is deliberately NOT in the registry: it matched
  nothing anywhere and is deleted, not silently aliased (design §2.3.1).
  ``system.view`` likewise does not exist.
* Audit mode: setting ``PERMISSIONS_ENFORCE`` (default True). When
  False, a would-deny is logged (``would_allow=False, enforced=False``)
  and the request is allowed — fail-open, LOGGED, staging only, never
  default-on in prod (design §5.2).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from functools import wraps
from typing import Any

from django.conf import settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from .audit_logging import log_permission_decision

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Canonical registry: semantic key -> real (app_label, codename) pairs.
#
# Every pair below must exist as a real auth.Permission row after the
# Batch C migrations, or the gate that uses it denies everyone
# (fail-closed — by design). CRUD codenames (view_/add_/change_/delete_)
# are created by Django for every model; the custom verbs are declared
# in the owning model's Meta.permissions (see the per-app 0002/0004
# migrations) and created by post_migrate.
#
# Legacy keys that call sites already use with REAL codenames
# (academics.view_classlevel, admissions.view_application, ...) are
# registered as-is so those call sites keep working unchanged.
# ---------------------------------------------------------------------------
PERMISSION_REGISTRY: dict[str, tuple[tuple[str, str], ...]] = {
    # --- Fees ------------------------------------------------------------
    "fees.view": (
        ("fees", "view_payment"),
        ("fees", "view_invoice"),
        ("fees", "view_moneyreceipt"),
    ),
    "fees.manage": (("fees", "change_payment"), ("fees", "change_invoice")),
    "fees.collect_payment": (("fees", "collect_payment"),),
    "fees.generate_invoice": (("fees", "generate_invoice"),),
    "fees.approve_waiver": (("fees", "approve_waiver"),),
    "fees.refund": (("fees", "refund_payment"),),
    # Separate key so teachers (fees.view, own-section due status only)
    # never get whole-school daily collection / due lists via fees.view.
    "fees.view_collection": (("fees", "view_payment"),),
    # --- Payroll ---------------------------------------------------------
    "payroll.view": (("payroll", "view_payrollrun"), ("payroll", "view_payslip")),
    "payroll.manage": (("payroll", "change_payrollrun"),),
    "payroll.approve": (("payroll", "approve_payroll"),),
    "payroll.mark_paid": (("payroll", "mark_payroll_paid"),),
    "payroll.post_accounting": (("payroll", "post_payroll_accounting"),),
    # --- Accounting ------------------------------------------------------
    "accounting.view": (("accounting", "view_journalentry"), ("accounting", "view_account")),
    "accounting.manage": (("accounting", "change_journalentry"),),
    "accounting.post_voucher": (("accounting", "post_voucher"),),
    "accounting.void_voucher": (("accounting", "void_voucher"),),
    "accounting.close_cashbook": (("accounting", "close_cashbook"),),
    "accounting.record_expense": (("accounting", "record_expense"),),
    "accounting.approve_expense": (("accounting", "approve_expense"),),
    # --- Students / guardians / staff ------------------------------------
    "students.view": (("students", "view_student"),),
    "students.manage": (("students", "change_student"),),
    "guardians.view": (("guardians", "view_guardian"),),
    "guardians.manage": (("guardians", "change_guardian"),),
    "staff.view": (("staff", "view_staff"),),
    "staff.manage": (("staff", "change_staff"),),
    "leave.apply": (("staff", "apply_leave"),),
    "leave.approve": (("staff", "approve_leave"),),
    # --- Academics / admissions ------------------------------------------
    "academics.view": (
        ("academics", "view_classlevel"),
        ("academics", "view_section"),
        ("academics", "view_subject"),
        ("academics", "view_routineslot"),
    ),
    "academics.manage": (
        ("academics", "change_classlevel"),
        ("academics", "change_section"),
        ("academics", "change_subject"),
        ("academics", "change_routineslot"),
    ),
    # Legacy real-codename keys already used by apps/academics/permissions.py
    "academics.view_classlevel": (("academics", "view_classlevel"),),
    "academics.change_classlevel": (("academics", "change_classlevel"),),
    "admissions.view": (("admissions", "view_application"),),
    "admissions.manage": (("admissions", "change_application"),),
    # Legacy real-codename keys already used by apps/admissions/permissions.py
    "admissions.view_application": (("admissions", "view_application"),),
    "admissions.change_application": (("admissions", "change_application"),),
    # --- Attendance ------------------------------------------------------
    "attendance.view": (
        ("attendance", "view_dailyattendance"),
        ("attendance", "view_periodattendance"),
    ),
    "attendance.manage": (("attendance", "change_dailyattendance"),),
    "attendance.take_period": (("attendance", "take_period_attendance"),),
    "attendance.approve_correction": (("attendance", "approve_attendance_correction"),),
    # --- Exams / results ---------------------------------------------------
    "exams.view": (("exams", "view_exam"), ("exams", "view_markentry")),
    "exams.manage": (("exams", "change_exam"),),
    "exams.enter_marks": (("exams", "enter_marks"),),
    "exams.lock_marks": (("exams", "lock_marks"),),
    "results.view": (("results", "view_examresult"), ("results", "view_subjectresult")),
    "results.manage": (("results", "change_examresult"),),
    "results.calculate": (("results", "calculate_results"),),
    "results.publish": (("results", "publish_results"),),
    # --- Operations --------------------------------------------------------
    "homework.view": (("homework", "view_homework"),),
    "homework.manage": (("homework", "change_homework"),),
    "library.view": (("library", "view_book"),),
    "library.manage": (("library", "change_book"),),
    "library.issue": (("library", "issue_book"),),
    "transport.view": (("transport", "view_vehicle"),),
    "transport.manage": (("transport", "change_vehicle"),),
    "transport.driver": (("transport", "drive_trip"),),
    "hostel.view": (("hostel", "view_hostel"),),
    "hostel.manage": (("hostel", "change_hostel"),),
    "hostel.warden": (("hostel", "warden_hostel"),),
    "events.view": (("events", "view_event"),),
    "events.manage": (("events", "change_event"),),
    "reports.view": (("reports", "view_reportdefinition"),),
    "reports.manage": (("reports", "change_reportdefinition"),),
    "audit.view": (("audit", "view_auditlog"),),
    "devices.view": (("devices", "view_device"),),
    "devices.manage": (("devices", "change_device"),),
    # No "punches" app exists; raw punches live in devices (RawPunch).
    "punches.view": (("devices", "view_rawpunch"),),
    "punches.manage": (("devices", "change_rawpunch"),),
    "institutions.view": (("institutions", "view_institution"),),
    "institutions.manage": (("institutions", "change_institution"),),
    "communications.view": (("communications", "view_notice"),),
    "communications.manage": (("communications", "change_notice"),),
    # --- Accounts (role / user administration) -----------------------------
    "accounts.manage_users": (("accounts", "manage_users"),),
    "accounts.manage_roles": (("accounts", "manage_roles"),),
}

# Reverse index: (app_label, codename) -> semantic keys containing it.
_CODENAME_TO_SEMANTIC: dict[tuple[str, str], list[str]] = {}
for _key, _pairs in PERMISSION_REGISTRY.items():
    for _pair in _pairs:
        _CODENAME_TO_SEMANTIC.setdefault(_pair, []).append(_key)


def resolve_semantic_key(semantic_key: str) -> tuple[tuple[str, str], ...]:
    """Return the real (app_label, codename) pairs for a semantic key.

    Raises KeyError for unknown keys — callers treat that as fail-closed.
    """
    return PERMISSION_REGISTRY[semantic_key]


def semantic_keys_for_codenames(
    codenames: Iterable[tuple[str, str]],
) -> list[str]:
    """Translate real (app_label, codename) pairs back to semantic keys.

    A semantic key is listed only when the caller holds EVERY codename
    in its set (a read set such as fees.view is not claimed from a single
    ``view_payment`` row). Used by MeView / JWT issuance so the frontend
    vocabulary finally matches something real.
    """
    held = set(codenames)
    out: list[str] = []
    for key, pairs in PERMISSION_REGISTRY.items():
        if all(pair in held for pair in pairs):
            out.append(key)
    return sorted(out)


def semantic_permissions_for_user(user: Any) -> list[str]:
    """Semantic keys a user holds via Role rows (or every key + ["*"] for superusers).

    Mirrors the MeView / JWT logic. Superuser still returns ["*"] — a
    bootstrap/recovery signal, not a routine permission (design §2.3.1) —
    AND every semantic key in the registry. The keys matter: the web UI
    (Batch C) grants only on semantic keys, never on "*" or user_type, so
    a superuser returning ["*"] alone would be denied every perm-gated
    page in the UI even though the backend allows them. The Flutter app
    keeps using the presence of "*" as its isSuperAdmin proxy.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if getattr(user, "is_superuser", False):
        return sorted(PERMISSION_REGISTRY) + ["*"]
    try:
        from .models import Role

        pairs = list(
            Role.objects.filter(assigned_users__user=user)
            .values_list("permissions__content_type__app_label", "permissions__codename")
            .distinct()
        )
    except Exception:
        return []
    pairs = [(app, code) for app, code in pairs if app and code]
    return semantic_keys_for_codenames(pairs)


def effective_role_codes(user: Any) -> list[str]:
    """Role codes a user holds via UserRole rows (exact codes, not names)."""
    if not user or not getattr(user, "is_authenticated", False):
        return []
    try:
        return list(user.user_roles.values_list("role__code", flat=True).distinct())
    except Exception:
        return []


def effective_roles(user: Any) -> set[str]:
    """Effective roles = {user_type} ∪ {Role codes} (design §6).

    Used for the all-three spec rule and for identity checks. "Teacher"
    means Role code == "teacher" exactly — never name-contains.
    """
    roles = set(effective_role_codes(user))
    user_type = getattr(user, "user_type", None)
    if user_type:
        roles.add(str(user_type))
    return roles


def user_has_semantic_permission(user: Any, semantic_key: str) -> bool:
    """Pure (non-audited) check: does this user hold this semantic key?

    Resolution order: superuser bypass, ``has_perm()`` (direct
    user_permissions / groups), Role lookup with the FULL real codename
    + app_label. No user_type / is_staff / teacher fallback.
    Returns False for unknown keys (fail-closed).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    try:
        pairs = PERMISSION_REGISTRY[semantic_key]
    except KeyError:
        return False
    for app_label, codename in pairs:
        try:
            if user.has_perm(f"{app_label}.{codename}"):
                return True
        except Exception:
            pass
        try:
            if user.user_roles.filter(
                role__permissions__codename=codename,
                role__permissions__content_type__app_label=app_label,
            ).exists():
                return True
        except Exception:
            continue
    return False


def teacher_section_student_ids(user: Any) -> set[Any] | None:
    """Student ids a teacher may see due-status for (own sections only).

    Returns None when the user is not a teacher at all (no scoping
    applies), otherwise the set of student ids enrolled in sections
    where the user is class teacher (Section.teacher_user /
    teacher_staff) or has a TeacherAssignment. Design §2.4: due *status*
    for own section, no payment-method/transaction detail, no other
    classes, no payroll/accounting.
    """
    if "teacher" not in effective_roles(user):
        return None
    try:
        from apps.academics.models import Section
        from apps.staff.models import TeacherAssignment
        from apps.students.models import StudentEnrollment

        section_ids = set(
            Section.objects.filter(
                teacher_user=user, is_deleted=False
            ).values_list("id", flat=True)
        )
        staff_ids = set(
            getattr(user, "staff_profile", None) and [user.staff_profile_id] or []
        )
        if staff_ids:
            section_ids |= set(
                Section.objects.filter(
                    teacher_staff_id__in=staff_ids, is_deleted=False
                ).values_list("id", flat=True)
            )
            section_ids |= set(
                TeacherAssignment.objects.filter(
                    teacher_id__in=staff_ids
                ).values_list("section_id", flat=True)
            )
        if not section_ids:
            return set()
        return set(
            StudentEnrollment.objects.filter(
                section_id__in=section_ids, status="active"
            ).values_list("student_id", flat=True)
        )
    except Exception:
        return set()


def _check_user_permission(
    user: Any, semantic_key: str, request: Request | None = None, view: Any = None
) -> tuple[bool, str]:
    """Core decision. Returns (would_allow, resolved_via).

    resolved_via ∈ {superuser, has_perm, role_codename, deny, unknown_key}.
    The teacher fallback is gone; there is no other path to allow.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False, "deny"
    if getattr(user, "is_superuser", False):
        return True, "superuser"
    pairs = PERMISSION_REGISTRY.get(semantic_key)
    if pairs is None:
        logger.warning("HasModulePermission: unknown semantic key %r — denying", semantic_key)
        return False, "unknown_key"
    for app_label, codename in pairs:
        try:
            if user.has_perm(f"{app_label}.{codename}"):
                return True, "has_perm"
        except Exception:
            pass
    for app_label, codename in pairs:
        try:
            if user.user_roles.filter(
                role__permissions__codename=codename,
                role__permissions__content_type__app_label=app_label,
            ).exists():
                return True, "role_codename"
        except Exception:
            continue
    return False, "deny"


def _apply_audit_mode(
    request: Request | None,
    view: Any,
    semantic_key: str,
    would_allow: bool,
    resolved_via: str,
) -> bool:
    """Log the decision; enforce PERMISSIONS_ENFORCE (default True).

    With ENFORCE=False the new Batch C classes log would_allow=False and
    return True (fail-open, LOGGED — staging only, never default-on in
    prod; design §5.2). The returned value is the enforced decision.
    """
    enforce = bool(getattr(settings, "PERMISSIONS_ENFORCE", True))
    log_permission_decision(
        request=request,
        view=view,
        semantic_key=semantic_key,
        resolved_via=resolved_via,
        would_allow=would_allow,
        enforced=enforce,
    )
    if would_allow:
        return True
    if not enforce:
        logger.warning(
            "PERMISSIONS_ENFORCE=False: allowing denied %s for user %s (audit mode)",
            semantic_key,
            getattr(getattr(request, "user", None), "username", "?"),
        )
        return True
    return False


def HasModulePermission(permission_codename: str) -> type[BasePermission]:
    """DRF permission class factory resolving a semantic key via the registry."""

    class ModulePermission(BasePermission):
        def has_permission(self, request: Request, view: APIView) -> bool:
            user = request.user
            would_allow, resolved_via = _check_user_permission(user, permission_codename)
            return _apply_audit_mode(request, view, permission_codename, would_allow, resolved_via)

        def has_object_permission(self, request: Request, view: APIView, obj: Any) -> bool:
            return self.has_permission(request, view)

    ModulePermission.__name__ = f"ModulePermission_{permission_codename.replace('.', '_')}"
    return ModulePermission


def require_module_permission(permission_codename: str) -> Callable:
    """View decorator enforcing a semantic key via the same resolver."""

    def decorator(view_func: Callable) -> Callable:
        @wraps(view_func)
        def _wrapped_view(self: Any, request: Request, *args: Any, **kwargs: Any) -> Any:
            user = request.user
            if not user or not user.is_authenticated:
                raise PermissionDenied("Authentication credentials were not provided.")
            would_allow, resolved_via = _check_user_permission(user, permission_codename)
            allowed = _apply_audit_mode(request, None, permission_codename, would_allow, resolved_via)
            if not allowed:
                raise PermissionDenied(
                    f"You do not possess the required permission: '{permission_codename}'."
                )
            return view_func(self, request, *args, **kwargs)

        return _wrapped_view

    return decorator
