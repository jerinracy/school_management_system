"""Structured permission-decision logging (Batch C Phase 0 / §5.2).

Every decision made by ``HasModulePermission`` and the fees / payroll /
accounting permission classes is emitted to the dedicated
``permissions.audit`` logger as one structured record — allow AND deny.
Never ``print()``. Fields per design §4 Phase 0:

    timestamp, user_id, username, user_type, is_superuser, is_staff,
    role_codes[], requested_codename, short_code, resolved_via, view/action,
    method, path, target ids, would_allow, enforced

The logger is wired in ``config/settings/base.py`` (``permissions.audit``
→ console handler with the PII redaction filter). Persisting these rows
to the audit app is a deployment concern: ship the structured log to
the existing log pipeline; the pre-deploy audit command
(``audit_permissions``) reads the live DB state, not these logs.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("permissions.audit")


def _target_ids(request: Any) -> dict[str, Any]:
    """Best-effort target ids from the request (never raises)."""
    ids: dict[str, Any] = {}
    try:
        data = getattr(request, "data", None) or {}
        query = getattr(request, "query_params", None) or {}
        for key in ("student_id", "invoice_id", "payment_id", "refund_id"):
            if isinstance(data, dict) and data.get(key):
                ids[key] = str(data[key])
            elif hasattr(query, "get") and query.get(key):
                ids[key] = str(query.get(key))
        kwargs = getattr(getattr(request, "resolver_match", None), "kwargs", None) or {}
        if isinstance(kwargs, dict) and kwargs.get("pk"):
            ids["object_id"] = str(kwargs["pk"])
    except Exception:
        pass
    return ids


def log_permission_decision(
    *,
    request: Any = None,
    view: Any = None,
    semantic_key: str = "",
    resolved_via: str = "deny",
    would_allow: bool = False,
    enforced: bool = True,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit one structured permission-decision record.

    Safe to call from any permission class: never raises, never touches
    the DB (logging must not fail the request it audits).
    """
    try:
        user = getattr(request, "user", None) if request is not None else None
        role_codes: list[str] = []
        try:
            if user is not None and getattr(user, "is_authenticated", False):
                role_codes = list(
                    user.user_roles.values_list("role__code", flat=True).distinct()
                )
        except Exception:
            role_codes = []
        record: dict[str, Any] = {
            "event": "permission_decision",
            "user_id": str(getattr(user, "id", "")) if user is not None else None,
            "username": getattr(user, "username", None),
            "user_type": getattr(user, "user_type", None),
            "is_superuser": bool(getattr(user, "is_superuser", False)),
            "is_staff": bool(getattr(user, "is_staff", False)),
            "role_codes": role_codes,
            "requested_codename": semantic_key,
            "short_code": semantic_key.split(".")[-1] if semantic_key else "",
            "resolved_via": resolved_via,
            "view": getattr(view, "__class__", type(view)).__name__ if view is not None else None,
            "action": getattr(view, "action", None),
            "method": getattr(request, "method", None),
            "path": getattr(request, "path", None),
            "would_allow": bool(would_allow),
            "enforced": bool(enforced),
        }
        record.update(_target_ids(request))
        if extra:
            record.update(extra)
        # Structured single-line record; the logging pipeline ships it.
        logger.info("permission_decision %s", record)
    except Exception:
        # Logging must never break a request.
        pass
