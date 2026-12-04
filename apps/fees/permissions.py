"""Permissions for Fee Management, Invoicing, and Waivers.

P0 hardening (Batch A, 2026-12-04 — DRAFT). ``CanCollectPayment`` /
``CanRefundPayment`` were defined here but never used by any view; the
payment actions now enforce them (see ``apps/fees/views.py``).

NOTE (Batch C dependency): ``HasModulePermission`` checks Django
``has_perm("<module>.<short>")`` and Role codenames. The analysis (P0 #14)
found those codenames do not match Django's real codenames, so role-based
checks may fail until Batch C fixes them. Superusers always pass
(``is_superuser`` bypass in ``HasModulePermission``). If a legitimate
collector is denied after this batch lands, that is the Batch C codename
bug, not this file — do not "fix" it by widening these classes to
``IsAuthenticated``.
"""
from typing import Any

from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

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
            return bool(
                hasattr(request.user, "guardian_profiles")
                and request.user.guardian_profiles.exists()
            )
        except Exception:
            return False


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
        return is_guardian_of_student(request.user, student)


class CanRequestRefund(BasePermission):
    """Staff with ``fees.refund`` OR guardian-of-the-student.

    Used by refund creation (the *request*). Approving / rejecting /
    processing a refund is staff-only (``CanRefundPayment``).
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
        return is_guardian_of_student(request.user, student)


class CanViewInvoiceDetail(BasePermission):
    """Allows staff with `fees.view` or the guardian of the student."""

    def has_object_permission(self, request: Request, view: APIView, obj: Any) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        if request.user.is_superuser:
            return True

        # Staff with permission
        if CanViewFees().has_permission(request, view):
            return True

        # Guardians of student can view
        guardians = (
            list(request.user.guardian_profiles.all())
            if hasattr(request.user, "guardian_profiles")
            else []
        )
        for g in guardians:
            if (
                hasattr(g, "students")
                and g.students.filter(id=getattr(obj, "student_id", None)).exists()
            ):
                return True

        return False
