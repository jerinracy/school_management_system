"""Permissions for Fee Management, Invoicing, and Waivers.

P0 Batch C (2026-12-05) — DRAFT, sandbox only, builds on Batch A
(``fix/p0-payment-blockers``).

Batch A note (now resolved): ``HasModulePermission`` used to check
invented short codenames that never existed as ``auth.Permission``
rows, so role-based checks failed until Batch C. The registry in
``apps/accounts/permissions.py`` now maps every semantic key to real
codenames; the aliases below resolve through it.

Changes in Batch C:
* New ``fees.view_collection`` alias (daily collection / due list,
  whole school) — teachers do NOT get it (design §3.1, D7).
* ``CanViewInvoiceDetail`` unifies on ``is_guardian_of_student()``
  (StudentGuardian row OR guardian_profiles M2M) — a guardian linked
  only via StudentGuardian used to fail detail view.
* Decision logging: the custom classes log every decision to the
  ``permissions.audit`` logger (design §4 Phase 0).
* ``CanCollectOrPayAsGuardian`` / ``CanRequestRefund`` keep Batch A's
  "unresolvable target -> let the view answer 400/404" behaviour; the
  view's scoped lookup is the backstop.
"""

from typing import Any

from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.audit_logging import log_permission_decision
from apps.accounts.permissions import HasModulePermission

# Lazy imports of Student / Invoice / Payment live inside the methods
# below: permissions.py is imported by views.py, and importing the fee
# models at module level would risk an import cycle via apps that import
# fees.permissions from their models. The guardian check itself lives in
# is_guardian_of_student() so views and permissions share one definition.

CanViewFees = HasModulePermission("fees.view")
CanManageFees = HasModulePermission("fees.manage")
CanGenerateInvoices = HasModulePermission("fees.generate_invoice")
CanApproveWaiver = HasModulePermission("fees.approve_waiver")
CanCollectPayment = HasModulePermission("fees.collect_payment")
CanRefundPayment = HasModulePermission("fees.refund")
CanViewCollection = HasModulePermission("fees.view_collection")


def is_guardian_of_student(user: Any, student: Any) -> bool:
    """True when ``user`` is a guardian of ``student``.

    Checks BOTH link shapes present in this codebase: the explicit
    ``StudentGuardian`` row (``guardian__user`` -> user, see
    ``apps/guardians/permissions.py``) and the ``guardian_profiles`` /
    ``students`` M2M the fee view querysets already use. A phone-number
    fallback (as in ``IsGuardianOfStudent``) is deliberately NOT used
    here: a phone match is too weak for money actions.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if student is None:
        return False
    student_id = getattr(student, "id", student)

    try:
        from apps.guardians.models import StudentGuardian

        if StudentGuardian.objects.filter(
            guardian__user=user, student_id=student_id
        ).exists():
            return True
    except Exception:
        pass

    try:
        for profile in list(user.guardian_profiles.all()):
            if hasattr(profile, "students") and profile.students.filter(
                id=student_id
            ).exists():
                return True
    except Exception:
        pass
    return False


def guardian_ward_ids(user: Any) -> set[Any]:
    """All student ids the user is guardian of, via BOTH link shapes."""
    ids: set[Any] = set()
    if not user or not getattr(user, "is_authenticated", False):
        return ids
    try:
        from apps.guardians.models import StudentGuardian

        ids |= set(
            StudentGuardian.objects.filter(guardian__user=user).values_list(
                "student_id", flat=True
            )
        )
    except Exception:
        pass
    try:
        for profile in list(user.guardian_profiles.all()):
            if hasattr(profile, "students"):
                ids |= set(profile.students.values_list("id", flat=True))
    except Exception:
        pass
    return ids


def _resolve_student_from_data(request: Request) -> Any | None:
    """Resolve the student a payment action targets, from request data.

    Looks for ``student_id``, then ``invoice_id`` -> invoice.student,
    then ``payment_id`` -> payment.student. Returns None when the target
    cannot be resolved (missing / malformed id): callers treat that as
    "let the serializer / view answer 400/404", not as a permission grant
    or denial — the permission layer must not turn a malformed request
    into a misleading 403, and the view's scoped lookup (404 on
    cross-tenant / non-ward objects) is the backstop.
    """
    data = getattr(request, "data", {}) or {}
    try:
        from apps.fees.models import Invoice, Payment
        from apps.students.models import Student

        student_id = data.get("student_id")
        if student_id:
            return Student.objects.filter(id=student_id).first()
        invoice_id = data.get("invoice_id")
        if invoice_id:
            invoice = Invoice.objects.filter(id=invoice_id).first()
            return invoice.student if invoice else None
        payment_id = data.get("payment_id")
        if payment_id:
            payment = Payment.objects.filter(id=payment_id).first()
            return payment.student if payment else None
    except Exception:
        return None
    return None


class CanViewFeesOrGuardian(BasePermission):
    """Staff with ``fees.view`` OR a guardian (any ward).

    Read-only payment/receipt/advance views: the queryset scoping in the
    views restricts guardians to their own wards, so the permission layer
    only needs to let guardians through the door. Plain authenticated
    users with neither are denied.
    """

    def has_permission(self, request: Request, view: APIView) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        if CanViewFees().has_permission(request, view):
            return True
        try:
            allowed = bool(
                hasattr(request.user, "guardian_profiles")
                and request.user.guardian_profiles.exists()
            ) or bool(guardian_ward_ids(request.user))
        except Exception:
            allowed = False
        log_permission_decision(
            request=request,
            view=view,
            semantic_key="fees.view",
            resolved_via="guardian" if allowed else "deny",
            would_allow=allowed,
            enforced=True,
        )
        return allowed


class CanCollectOrPayAsGuardian(BasePermission):
    """Staff with ``fees.collect_payment`` OR guardian-of-the-student.

    Used by counter / initiate-online / verify / apply-advance. A guardian
    may pay for their own ward but never for another student; a collector
    may pay for any student in their own institution (the view additionally
    enforces the tenant match and returns 404 cross-tenant). Anyone else
    — e.g. a student paying their own fees at the counter — is denied.
    """

    def has_permission(self, request: Request, view: APIView) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        if CanCollectPayment().has_permission(request, view):
            return True
        student = _resolve_student_from_data(request)
        if student is None:
            # Target unresolvable here: let the serializer/view answer
            # 400/404 rather than inventing a 403.
            return True
        allowed = is_guardian_of_student(request.user, student)
        log_permission_decision(
            request=request,
            view=view,
            semantic_key="fees.collect_payment",
            resolved_via="guardian" if allowed else "deny",
            would_allow=allowed,
            enforced=True,
            extra={"target_student_id": str(getattr(student, "id", ""))},
        )
        return allowed


class CanRequestRefund(BasePermission):
    """Staff with ``fees.refund`` OR guardian-of-the-student.

    Used by refund creation (the *request*). Approving / rejecting /
    processing a refund is staff-only (``CanRefundPayment`` + the
    Super-Admin-only approve rule in the views).
    """

    def has_permission(self, request: Request, view: APIView) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        if CanRefundPayment().has_permission(request, view):
            return True
        student = _resolve_student_from_data(request)
        if student is None:
            return True
        allowed = is_guardian_of_student(request.user, student)
        log_permission_decision(
            request=request,
            view=view,
            semantic_key="fees.refund",
            resolved_via="guardian" if allowed else "deny",
            would_allow=allowed,
            enforced=True,
            extra={"target_student_id": str(getattr(student, "id", ""))},
        )
        return allowed


class CanViewInvoiceDetail(BasePermission):
    """Allows staff with `fees.view` or the guardian of the student.

    Batch C: the guardian check is unified on is_guardian_of_student()
    (StudentGuardian row OR guardian_profiles M2M) — previously only
    the M2M was checked, so a guardian linked only via StudentGuardian
    failed detail view even though payment actions accepted them.
    """

    def has_object_permission(self, request: Request, view: APIView, obj: Any) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        if request.user.is_superuser:
            return True

        # Staff with permission
        if CanViewFees().has_permission(request, view):
            return True

        # Guardians of the student (either link shape).
        allowed = is_guardian_of_student(request.user, getattr(obj, "student", None))
        log_permission_decision(
            request=request,
            view=view,
            semantic_key="fees.view",
            resolved_via="guardian" if allowed else "deny",
            would_allow=allowed,
            enforced=True,
            extra={"target_student_id": str(getattr(obj, "student_id", "") or "")},
        )
        return allowed
