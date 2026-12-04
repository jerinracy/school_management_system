"""RBAC and self-service permissions for Payroll Management.

Batch C (2026-12-05) — DRAFT, sandbox only.

* ``payroll.approve`` and ``payroll.mark_paid`` are SEPARATE keys (D6):
  Super Admin approves the run; a different person (Admin / Accountant /
  Clerk) executes mark_paid. The service enforces approver != executor.
* ``payroll.post_accounting`` is its own key (post a run to the GL).
* Teachers NO LONGER pass ``payroll.view``: the teacher "view" wildcard
  is deleted, and the teacher role holds no payroll key — so teachers
  lose the BEFTN bank-advice export and all-payslips access they had
  by accident. Staff see only their own payslip unless they also hold
  ``payroll.view`` via a Role.
"""

from typing import Any

from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.audit_logging import log_permission_decision
from apps.accounts.permissions import HasModulePermission

CanViewPayroll = HasModulePermission("payroll.view")
CanManagePayroll = HasModulePermission("payroll.manage")
CanApprovePayroll = HasModulePermission("payroll.approve")
CanMarkPayrollPaid = HasModulePermission("payroll.mark_paid")
CanPostPayrollAccounting = HasModulePermission("payroll.post_accounting")


class IsPayrollAdminOrSelf(BasePermission):
    """Allow payroll viewers full tenant access, or staff access to their own payslips.

    Batch C: the object check no longer treats "passes CanViewPayroll"
    as the only staff path — a teacher used to pass it via the "view"
    wildcard and then see EVERY payslip + PDFs. Now CanViewPayroll only
    passes for a real payroll.view grant; everyone else is limited to
    ``obj.staff.user == request.user``.
    """

    def has_permission(self, request: Request, view: APIView) -> bool:
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request: Request, view: APIView, obj: Any) -> bool:
        if CanViewPayroll().has_permission(request, view):
            return True
        allowed = bool(
            hasattr(obj, "staff")
            and getattr(obj.staff, "user_id", None) == request.user.id
        )
        log_permission_decision(
            request=request,
            view=view,
            semantic_key="payroll.view",
            resolved_via="self" if allowed else "deny",
            would_allow=allowed,
            enforced=True,
        )
        return allowed
