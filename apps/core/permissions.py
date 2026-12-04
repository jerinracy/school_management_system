"""Core DRF permission classes."""

import logging
from typing import Any

from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from apps.core.middleware import check_admin_security

logger = logging.getLogger("permissions.audit")


def is_super_admin(user: Any) -> bool:
    """THE single definition of "super admin" (Batch C §2.3.2).

    A super admin is a Django superuser AND user_type == "superadmin".
    A user_type=superadmin who is not is_superuser fails it (fix by
    provisioning, not by widening the check); an is_superuser who is
    not user_type=superadmin fails it too. All three historical
    definitions (is_superuser-only, user_type-only, hybrid) are
    replaced by this one.
    """
    return bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_superuser", False)
        and getattr(user, "user_type", None) == "superadmin"
    )


class AdminSecurityPermission(BasePermission):
    """DRF permission enforcing Admin 2FA and IP allowlist for JWT/API requests."""

    def has_permission(self, request: Request, view: Any) -> bool:
        django_req = getattr(request, "_request", request)
        violation = check_admin_security(django_req, getattr(request, "user", None))
        if violation is not None:
            code, message = violation
            raise PermissionDenied(detail=message, code=code)
        return True


class DenyAll(BasePermission):
    """Denies all requests. Default strict fallback."""

    def has_permission(self, request: Request, view: Any) -> bool:
        return False


class IsSuperAdmin(BasePermission):
    """Allows access only to super admins (is_superuser AND
    user_type == "superadmin") — see is_super_admin() above."""

    def has_permission(self, request: Request, view: Any) -> bool:
        return is_super_admin(getattr(request, "user", None))


class IsTenantUser(BasePermission):
    """Allows access only to authenticated users attached to an institution."""

    def has_permission(self, request: Request, view: Any) -> bool:
        return bool(
            request.user
            and request.user.is_authenticated
            and (
                getattr(request.user, "institution_id", None) is not None
                or request.user.is_superuser
            )
        )


class IsSameTenant(BasePermission):
    """Ensures object belongs to the user's institution."""

    def has_object_permission(self, request: Request, view: Any, obj: Any) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False

        if request.user.is_superuser:
            return True

        user_institution_id = getattr(request.user, "institution_id", None)
        obj_institution_id = getattr(obj, "institution_id", None)

        # Batch C: a missing institution_id on either side is a DENY,
        # logged — never a silent pass (an object without a tenant must
        # not be readable by guessing it has none).
        if not user_institution_id or not obj_institution_id:
            logger.warning(
                "IsSameTenant deny: missing institution_id user=%s obj=%s",
                getattr(request.user, "username", "?"),
                getattr(obj, "pk", "?"),
            )
            return False

        return bool(user_institution_id == obj_institution_id)
