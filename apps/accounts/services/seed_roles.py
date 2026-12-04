"""Seeded system roles and their permission sets (Batch C Phase 2, D2/D3/D5/D8).

One source of truth for "which semantic keys does role X hold", used by:

* the ``seed_roles`` management command (run at deploy / on demand), and
* ``create_portal_user_for_staff`` / ``UserCreateSerializer`` via
  ``ensure_system_role_permissions`` (self-healing: a freshly
  ``get_or_create``-d system role gets its intended set immediately).

The data migration ``accounts/migrations/0003_seed_system_roles.py``
contains its OWN inline copy of this mapping on purpose: migrations
must never import app code that can change later. Keep the two copies
in sync when the matrix changes; the migration reports any drift it
finds at run time.

Decisions applied (TINA approved D1-D12 as recommended):
* D2: seed all 13 user_type roles per institution (code = user_type
  value, is_system=True), editable by Super Admin afterwards.
* D3: two levels — Accountant (senior, record + prepare + post +
  mark_paid) vs Clerk (junior, record-only: no post_voucher, no
  close_cashbook, no post_accounting).
* D5: refund / expense approval is Super Admin only for now (no
  threshold). ``fees.refund`` grants request + process; approve/reject
  is additionally enforced Super-Admin-only in the refund views.
* D8: Accountant / Clerk record expenses (accounting.record_expense),
  Super Admin approves (accounting.approve_expense).
* D6: payroll.approve (Super Admin only) and payroll.mark_paid are
  separate keys; the service enforces approver != executor.
* D7: teachers get fees.view for OWN-SECTION due status only — the
  queryset scoping in the fees views enforces the section limit; they
  do NOT get fees.view_collection, payroll.view or accounting.view.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from apps.accounts.permissions import PERMISSION_REGISTRY

# Role code -> semantic keys (design §3 matrix). "superadmin" is the
# special value ALL (every registry key); it is expanded at seed time so
# the Role row holds concrete Permission rows, not a wildcard.
SYSTEM_ROLE_PERMISSION_SETS: dict[str, list[str]] = {
    "superadmin": ["*"],  # expanded to every registry key
    "admin": [
        "fees.view", "fees.view_collection", "fees.collect_payment",
        "fees.generate_invoice", "fees.refund", "fees.manage",
        "payroll.view", "payroll.manage", "payroll.mark_paid",
        "payroll.post_accounting",
        "accounting.view", "accounting.manage", "accounting.post_voucher",
        "accounting.record_expense", "accounting.close_cashbook",
        "students.view", "students.manage",
        "guardians.view", "guardians.manage",
        "staff.view", "staff.manage", "leave.approve",
        "academics.view", "academics.manage",
        "admissions.view", "admissions.manage",
        "attendance.view", "attendance.manage", "attendance.take_period",
        "attendance.approve_correction",
        "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
        "results.view", "results.manage", "results.calculate", "results.publish",
        "homework.view", "homework.manage",
        "library.view", "library.manage", "library.issue",
        "transport.view", "transport.manage",
        "hostel.view", "hostel.manage", "hostel.warden",
        "events.view", "events.manage",
        "reports.view", "reports.manage",
        "audit.view",
        "devices.view", "devices.manage",
        "institutions.view", "institutions.manage",
        "communications.view", "communications.manage",
        "accounts.manage_users", "accounts.manage_roles",
    ],
    "head_teacher": [
        "fees.view",
        "students.view", "students.manage",
        "guardians.view", "guardians.manage",
        "staff.view",
        "academics.view", "academics.manage",
        "admissions.view",
        "attendance.view", "attendance.manage", "attendance.take_period",
        "attendance.approve_correction",
        "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
        "results.view", "results.manage", "results.calculate",
        "homework.view", "homework.manage",
        "library.view",
        "transport.view",
        "hostel.view",
        "events.view", "events.manage",
        "reports.view",
        "institutions.view",
        "communications.view", "communications.manage",
    ],
    "assistant_head": [
        "fees.view",
        "students.view", "students.manage",
        "guardians.view", "guardians.manage",
        "staff.view",
        "academics.view", "academics.manage",
        "admissions.view",
        "attendance.view", "attendance.manage", "attendance.take_period",
        "attendance.approve_correction",
        "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
        "results.view", "results.manage", "results.calculate",
        "homework.view", "homework.manage",
        "library.view",
        "transport.view",
        "hostel.view",
        "events.view", "events.manage",
        "reports.view",
        "institutions.view",
        "communications.view", "communications.manage",
    ],
    # Teacher: explicit real-codename grants only. fees.view is
    # section-scoped by the fees querysets (own-section due status, no
    # method/transaction detail). No payroll, no accounting, no
    # whole-school collection / due list.
    "teacher": [
        "fees.view",
        "students.view",
        "academics.view",
        "attendance.view", "attendance.take_period",
        "exams.view", "exams.enter_marks",
        "results.view",
        "homework.view", "homework.manage",
        "library.view",
        "events.view",
        "communications.view",
    ],
    "accountant": [
        "fees.view", "fees.view_collection", "fees.collect_payment",
        "fees.generate_invoice", "fees.refund",
        "payroll.view", "payroll.manage", "payroll.mark_paid",
        "payroll.post_accounting",
        "accounting.view", "accounting.manage", "accounting.post_voucher",
        "accounting.record_expense", "accounting.close_cashbook",
        "reports.view",
    ],
    # Clerk: record-only (D3). No post_voucher, no close_cashbook, no
    # post_accounting, no approve_*.
    "clerk": [
        "fees.view", "fees.view_collection", "fees.collect_payment",
        "fees.generate_invoice", "fees.refund",
        "payroll.view", "payroll.manage", "payroll.mark_paid",
        "accounting.view", "accounting.manage",
        "accounting.record_expense",
        "reports.view",
    ],
    "librarian": [
        "library.view", "library.manage", "library.issue",
        "students.view",
        "communications.view",
        "events.view",
    ],
    "staff": ["events.view", "communications.view"],
    "student": [
        "fees.view",
        "students.view",
        "academics.view",
        "attendance.view",
        "exams.view",
        "results.view",
        "homework.view",
        "library.view",
        "events.view",
        "communications.view",
    ],
    "guardian": [
        "fees.view",
        "students.view",
        "attendance.view",
        "exams.view",
        "results.view",
        "homework.view",
        "library.view",
        "events.view",
        "communications.view",
    ],
    "driver": ["transport.view", "transport.driver", "events.view", "communications.view"],
    "security": ["devices.view", "events.view", "communications.view"],
}

SYSTEM_ROLE_CODES: list[str] = list(SYSTEM_ROLE_PERMISSION_SETS)

# Display names for seeded roles (code = user_type value).
SYSTEM_ROLE_NAMES: dict[str, str] = {
    "superadmin": "Super Admin",
    "admin": "Institution Admin",
    "head_teacher": "Head Teacher",
    "assistant_head": "Assistant Head Teacher",
    "teacher": "Teacher",
    "accountant": "Accountant",
    "clerk": "Clerk",
    "librarian": "Librarian",
    "staff": "Office Staff",
    "student": "Student",
    "guardian": "Guardian",
    "driver": "Driver",
    "security": "Security",
}


def semantic_keys_for_role(code: str) -> list[str]:
    """Expand a role code to its semantic keys ("*" -> every registry key)."""
    keys = SYSTEM_ROLE_PERMISSION_SETS.get(code, [])
    if keys == ["*"]:
        return sorted(PERMISSION_REGISTRY)
    return list(keys)


def permission_rows_for_semantic_keys(semantic_keys: list[str]) -> list[Permission]:
    """Resolve semantic keys to real Permission rows (creating the custom
    ones if post_migrate has not run yet — a data migration / seed run
    must not depend on migration ordering for these rows to exist)."""
    rows: list[Permission] = []
    seen: set[int] = set()
    for key in semantic_keys:
        for app_label, codename in PERMISSION_REGISTRY.get(key, ()):  # unknown keys: skip, logged by caller
            # The Permission row is keyed by (content_type, codename);
            # find it if it exists, else create it against the owning
            # model's content type (backstop for custom verbs when
            # post_migrate has not run yet).
            perm = Permission.objects.filter(
                content_type__app_label=app_label, codename=codename
            ).first()
            if perm is None:
                perm = _create_permission_row(app_label, codename)
            if perm is not None and perm.id not in seen:
                seen.add(perm.id)
                rows.append(perm)
    return rows


def _create_permission_row(app_label: str, codename: str) -> Permission | None:
    """Create a Permission row for a custom verb whose model we know.

    Maps (app_label, codename) to the owning model via
    CUSTOM_PERMISSION_MODELS; CRUD codenames should already exist, so
    this is only a backstop for custom verbs when post_migrate has not
    run yet (e.g. inside the seed data migration).
    """
    from django.apps import apps as django_apps

    model_name = CUSTOM_PERMISSION_MODELS.get((app_label, codename))
    if model_name is None:
        return None
    try:
        model = django_apps.get_model(app_label, model_name)
    except Exception:
        return None
    content_type = ContentType.objects.get_for_model(model)
    name = codename.replace("_", " ").title()
    perm, _ = Permission.objects.get_or_create(
        content_type=content_type, codename=codename, defaults={"name": f"Can {name.lower()}"}
    )
    return perm


# (app_label, custom codename) -> owning model (Meta.permissions declarer).
CUSTOM_PERMISSION_MODELS: dict[tuple[str, str], str] = {
    ("fees", "collect_payment"): "Payment",
    ("fees", "generate_invoice"): "Invoice",
    ("fees", "approve_waiver"): "StudentWaiver",
    ("fees", "refund_payment"): "Refund",
    ("payroll", "approve_payroll"): "PayrollRun",
    ("payroll", "mark_payroll_paid"): "PayrollRun",
    ("payroll", "post_payroll_accounting"): "PayrollRun",
    ("accounting", "post_voucher"): "JournalEntry",
    ("accounting", "void_voucher"): "JournalEntry",
    ("accounting", "close_cashbook"): "CashbookClosing",
    ("accounting", "record_expense"): "JournalEntry",
    ("accounting", "approve_expense"): "JournalEntry",
    ("accounts", "manage_users"): "User",
    ("accounts", "manage_roles"): "Role",
    ("staff", "apply_leave"): "LeaveRequest",
    ("staff", "approve_leave"): "LeaveRequest",
    ("attendance", "take_period_attendance"): "PeriodAttendance",
    ("attendance", "approve_attendance_correction"): "AttendanceCorrection",
    ("exams", "enter_marks"): "MarkEntry",
    ("exams", "lock_marks"): "MarkEntry",
    ("results", "calculate_results"): "ExamResult",
    ("results", "publish_results"): "ExamResult",
    ("library", "issue_book"): "BookIssue",
    ("transport", "drive_trip"): "TripLog",
    ("hostel", "warden_hostel"): "Hostel",
}


@transaction.atomic
def seed_system_roles(institution: Any, *, dry_run: bool = False) -> dict[str, Any]:
    """Create/update the 13 system roles for one institution.

    Returns a report dict: per role, the permissions added / removed /
    kept. Hand-attached permissions NOT in the intended set are REMOVED
    and reported (never silently kept): they did nothing before Batch C
    and would suddenly grant access once codenames became real
    (design §1.8). Pass dry_run=True for a report without writes.
    """
    from apps.accounts.models import Role

    report: dict[str, Any] = {"institution_id": str(institution.id), "roles": {}}
    for code in SYSTEM_ROLE_CODES:
        role, _ = Role.objects.get_or_create(
            institution=institution,
            code=code,
            defaults={"name": SYSTEM_ROLE_NAMES[code], "is_system": True},
        )
        if not role.is_system:
            role.is_system = True
            if not dry_run:
                role.save(update_fields=["is_system"])
        intended = permission_rows_for_semantic_keys(semantic_keys_for_role(code))
        intended_ids = {p.id for p in intended}
        current_ids = set(role.permissions.values_list("id", flat=True))
        added = intended_ids - current_ids
        removed = current_ids - intended_ids
        kept = current_ids & intended_ids
        report["roles"][code] = {
            "role_id": str(role.id),
            "added": sorted(
                Permission.objects.filter(id__in=added).values_list("codename", flat=True)
            ),
            "removed": sorted(
                Permission.objects.filter(id__in=removed).values_list("codename", flat=True)
            ),
            "kept": sorted(
                Permission.objects.filter(id__in=kept).values_list("codename", flat=True)
            ),
        }
        if not dry_run:
            if added:
                role.permissions.add(*Permission.objects.filter(id__in=added))
            if removed:
                role.permissions.remove(*Permission.objects.filter(id__in=removed))
    return report


def ensure_system_role_permissions(role: Any) -> dict[str, Any]:
    """Apply the intended permission set to one system role row.

    Used by provisioning paths so a freshly created system role is
    usable immediately, even if ``seed_roles`` has not run yet for that
    institution. Non-system roles are left untouched.
    """
    if not getattr(role, "is_system", False):
        return {"role": getattr(role, "code", "?"), "skipped": "not a system role"}
    intended = permission_rows_for_semantic_keys(
        semantic_keys_for_role(getattr(role, "code", ""))
    )
    intended_ids = {p.id for p in intended}
    current_ids = set(role.permissions.values_list("id", flat=True))
    added = intended_ids - current_ids
    removed = current_ids - intended_ids
    if added:
        role.permissions.add(*Permission.objects.filter(id__in=added))
    if removed:
        role.permissions.remove(*Permission.objects.filter(id__in=removed))
    return {
        "role": role.code,
        "added": sorted(Permission.objects.filter(id__in=added).values_list("codename", flat=True)),
        "removed": sorted(
            Permission.objects.filter(id__in=removed).values_list("codename", flat=True)
        ),
    }
