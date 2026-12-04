"""Superuser money-action controls (Batch C design §5.1).

Rules, applied by the money views (counter, refund approve / process,
voucher post / void, payroll approve / mark_paid):

1. Mandatory ``reason`` — a superuser money action without a reason in
   the request (``reason`` field, or ``notes`` for the counter endpoint)
   is rejected with 400. The reason is recorded in the immutable audit
   log, not just in a log line.
2. TOTP required — a super-admin performing a money action must have
   TOTP enabled AND present a valid current ``totp_code`` for this
   request. ``is_totp_enabled`` alone proves enrolment, not possession
   of the device at action time.
3. Every superuser money action writes an immutable ``AuditLog`` row
   (action ``PAYMENT`` / ``APPROVE`` / ``REJECT`` / ``OVERRIDE``) with
   the reason in ``metadata``, so the weekly report command
   (``report_superuser_money_actions``) can list them for TINA / Super
   Admin review. The superuser bypass is kept for bootstrap / recovery
   but is time-boxed and audited — never a routine path.
"""

from __future__ import annotations

from typing import Any

from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.services.totp import verify_totp_code
from apps.core.permissions import is_super_admin


def _request_reason(request: Any) -> str:
    data = getattr(request, "data", None) or {}
    if isinstance(data, dict):
        for key in ("reason", "rejection_reason", "notes", "narration"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def validate_money_action_request(request: Any) -> str:
    """Validate the §5.1 preconditions for a money action (reason +
    super-admin TOTP). Returns the reason. Call BEFORE the service
    executes the money movement; call ``record_money_action`` AFTER it
    succeeds so a failed action never gets an audit row claiming it
    happened.
    """
    user = getattr(request, "user", None)
    reason = _request_reason(request)
    if not reason:
        raise ValidationError(
            {"reason": "A reason is mandatory for this money action (Batch C §5.1)."}
        )

    if user is not None and is_super_admin(user):
        if not getattr(user, "is_totp_enabled", False):
            raise PermissionDenied(
                "Super-admin money actions require TOTP to be enabled on the account."
            )
        data = getattr(request, "data", None) or {}
        code = data.get("totp_code") if isinstance(data, dict) else None
        secret = getattr(user, "totp_secret", "") or ""
        if not code or not verify_totp_code(secret, str(code)):
            raise PermissionDenied(
                "Super-admin money actions require a valid current TOTP code "
                "(field: totp_code)."
            )
    return reason


def require_money_action_context(
    request: Any,
    *,
    action: str,
    module: str,
    target_model: str,
    target_id: Any,
    target_repr: str = "",
) -> str:
    """Validate AND record a money action in one call, for actions whose
    target already exists and whose service call cannot meaningfully
    fail after validation (kept for callers that prefer one step).
    Prefer validate → service → record_money_action when the target is
    created by the action (e.g. counter payments).
    """
    reason = validate_money_action_request(request)
    record_money_action(
        request=request,
        action=action,
        module=module,
        target_model=target_model,
        target_id=target_id,
        target_repr=target_repr,
        reason=reason,
    )
    return reason


def record_money_action(
    *,
    request: Any,
    action: str,
    module: str,
    target_model: str,
    target_id: Any,
    target_repr: str,
    reason: str,
) -> None:
    """Append an immutable AuditLog row. Best-effort: never breaks the action."""
    try:
        from apps.audit.models import AuditLog

        user = getattr(request, "user", None)
        institution = getattr(user, "institution", None) if user is not None else None
        AuditLog.objects.create(
            institution=institution,
            actor=user if user is not None and getattr(user, "is_authenticated", False) else None,
            actor_username=getattr(user, "username", "") or "",
            action=action,
            module=module,
            target_model=target_model,
            target_object_id=str(target_id) if target_id is not None else "",
            target_repr=target_repr or "",
            ip_address=getattr(request, "META", {}).get("REMOTE_ADDR"),
            user_agent=(getattr(request, "META", {}).get("HTTP_USER_AGENT", "") or "")[:512],
            metadata={
                "money_reason": reason,
                "is_super_admin": bool(user is not None and is_super_admin(user)),
                "user_type": getattr(user, "user_type", None),
            },
        )
    except Exception:
        # Audit persistence must not fail the money action itself; the
        # structured permissions.audit log line is the backstop.
        import logging

        logging.getLogger("permissions.audit").warning(
            "money_action audit row failed: %s %s %s reason=%r",
            module,
            action,
            target_model,
            reason,
        )
