"""Role-based permissions for grading scales, results tabulation, and publications."""

from rest_framework.permissions import BasePermission

from apps.accounts.permissions import HasModulePermission

CanViewResults = HasModulePermission("results.view")
CanManageGrading = HasModulePermission("results.manage")
CanCalculateResults = HasModulePermission("results.calculate")
CanPublishResults = HasModulePermission("results.publish")


class CanViewResultsOrSelf(BasePermission):
    """
    Allows staff/teachers with results.view permission, OR students and guardians
    viewing published academic results for themselves or their wards.
    """

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        if getattr(user, "user_type", None) in ["student", "guardian"]:
            return True
        if hasattr(user, "user_roles"):
            roles = set(user.user_roles.values_list("role__code", flat=True))
            if "student" in roles or "guardian" in roles:
                return True
        return HasModulePermission("results.view")().has_permission(request, view)
