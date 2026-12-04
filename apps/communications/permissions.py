"""Custom permissions for communications module.

Batch C (2026-12-05) — DRAFT, sandbox only.

Fixed: the old classes read ``user.user_types`` (plural) — User only
has the singular ``user_type``, so the set-intersection was always
empty and non-superusers were always denied — and checked values
(``institution_admin``, ``principal``, ``headmaster``) that are not
UserType values at all. The new classes check the singular
``user_type`` with REAL role values, plus the registry
(``communications.manage``) so a Role grant works too.
"""

from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.accounts.permissions import user_has_semantic_permission

# user_type values that administer communications (real UserType values).
COMMUNICATIONS_ADMINS = {"superadmin", "admin", "head_teacher", "assistant_head"}
NOTICE_WRITERS = COMMUNICATIONS_ADMINS | {"teacher"}


class IsCommunicationsAdmin(BasePermission):
    """Allows full access to institution admins and superusers."""

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        if getattr(user, "is_superuser", False):
            return True
        if getattr(user, "user_type", None) in COMMUNICATIONS_ADMINS:
            return True
        return user_has_semantic_permission(user, "communications.manage")


class IsNoticeAdminOrReadOnly(BasePermission):
    """Read-only for all authenticated users; write access for admins and teachers."""

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        if getattr(user, "is_superuser", False):
            return True
        if getattr(user, "user_type", None) in NOTICE_WRITERS:
            return True
        return user_has_semantic_permission(user, "communications.manage")


class IsThreadParticipant(BasePermission):
    """Allows access only to participants (Teacher, Guardian, or Student) or institution admins."""

    def has_object_permission(self, request, view, obj):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        # Batch C: singular user_type with real values (was user_types
        # plural + "institution_admin", which never matched anything).
        if getattr(user, "is_superuser", False) or getattr(user, "user_type", None) in (
            "superadmin",
            "admin",
            "head_teacher",
            "assistant_head",
        ):
            return True

        target = obj.thread if hasattr(obj, "thread") else obj
        participant_ids = {
            getattr(getattr(target, "teacher", None), "user_id", None),
            getattr(getattr(target, "guardian", None), "user_id", None),
            getattr(getattr(target, "student", None), "user_id", None),
        }
        if user.id in participant_ids:
            return True

        # Fallback check for student user by phone or profile linkage
        if target.student and (
            target.student.user_id == user.id
            or (target.student.phone and target.student.phone == getattr(user, "phone", None))
        ):
            if target.student.user_id is None:
                target.student.user = user
                target.student.save(update_fields=["user"])
            return True

        # Fallback check for guardian user by phone or guardian_profiles
        if target.guardian and (
            target.guardian.user_id == user.id
            or (target.guardian.phone and target.guardian.phone == getattr(user, "phone", None))
            or (
                hasattr(user, "guardian_profiles")
                and user.guardian_profiles.filter(id=target.guardian_id).exists()
            )
        ):
            if target.guardian.user_id is None:
                target.guardian.user = user
                target.guardian.save(update_fields=["user"])
            return True

        return False
