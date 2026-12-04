"""Permissions for Accounting, Vouchers, Cashbook and Financial Reports.

Batch C (2026-12-05) — DRAFT, sandbox only.

``IsAccountantOrAdmin`` is REWRITTEN: the old version admitted any
``user_type`` admin/superadmin OR any ``is_staff=True`` user (wide),
plus a dead ``user.role`` attribute check (User has no ``role``
attribute). The new version checks Role codenames through the registry
only — ``is_staff`` alone grants NOTHING in fees / payroll /
accounting, and ``user_type`` alone grants nothing either.

* Safe methods: ``accounting.view`` (read GL / cashbook).
* Unsafe methods: ``accounting.manage`` (chart of accounts / budgets /
  voucher preparation).
* Post / void / close / record / approve have their own keys and are
  wired per-action in the views; the unused aliases
  (CanPostVouchers / CanCloseCashbook / CanManageAccounting) are now
  actually used.
"""

from typing import Any

from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.accounts.permissions import (
    HasModulePermission,
    _apply_audit_mode,
    _check_user_permission,
)

CanViewAccounting = HasModulePermission("accounting.view")
CanManageAccounting = HasModulePermission("accounting.manage")
CanPostVouchers = HasModulePermission("accounting.post_voucher")
CanVoidVouchers = HasModulePermission("accounting.void_voucher")
CanCloseCashbook = HasModulePermission("accounting.close_cashbook")
CanRecordExpense = HasModulePermission("accounting.record_expense")
CanApproveExpense = HasModulePermission("accounting.approve_expense")


class IsAccountantOrAdmin(BasePermission):
    """Registry-based accounting gate (replaces the is_staff blanket).

    Read (safe methods): holder of ``accounting.view``.
    Write: holder of ``accounting.manage``.
    Superusers pass (bootstrap bypass, audited elsewhere). Nothing
    else — in particular not ``is_staff``, not ``user_type``, not a
    ``user.role`` attribute that does not exist.
    """

    def has_permission(self, request: Request, view: APIView) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        key = "accounting.view" if request.method in SAFE_METHODS else "accounting.manage"
        would_allow, resolved_via = _check_user_permission(request.user, key)
        return _apply_audit_mode(request, view, key, would_allow, resolved_via)

    def has_object_permission(self, request: Request, view: APIView, obj: Any) -> bool:
        return self.has_permission(request, view)
