"""Django admin configuration for accounts models."""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib import messages
from django.core.exceptions import ValidationError

from .models import LoginAttempt, OTPChallenge, Role, User, UserRole, UserSession


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = (
        "username",
        "phone",
        "email",
        "full_name",
        "user_type",
        "institution",
        "is_active",
        "is_staff",
    )
    list_filter = ("user_type", "is_active", "is_staff", "institution")
    search_fields = ("username", "phone", "email", "full_name")
    ordering = ("-date_joined",)
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (
            "Personal info",
            {"fields": ("full_name", "email", "phone", "avatar", "language_preference")},
        ),
        ("Tenant info", {"fields": ("institution", "user_type", "must_change_password")}),
        (
            "Permissions",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "institution", "is_system", "created_at")
    list_filter = ("is_system", "institution")
    search_fields = ("name", "code", "institution__name_en")

    def delete_model(self, request, obj):
        if obj.is_system:
            self.message_user(
                request, "System roles are protected against deletion.", messages.ERROR
            )
            return
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        system = queryset.filter(is_system=True)
        if system.exists():
            self.message_user(
                request,
                f"{system.count()} system role(s) were NOT deleted (protected).",
                messages.WARNING,
            )
        super().delete_queryset(request, queryset.filter(is_system=False))


@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "branch", "created_at")
    list_filter = ("role", "branch")
    search_fields = ("user__username", "role__name")

    def save_model(self, request, obj, form, change):
        # Delegate to the single assign_role writer (design §6): the
        # all-three spec rule is enforced here too. An existing
        # assignment is left untouched; a triple-creating one is
        # refused with a message instead of saved.
        from .services.roles import assign_role as assign_role_service

        try:
            user_role, _ = assign_role_service(obj.user, obj.role, obj.branch)
        except ValidationError as exc:
            self.message_user(request, f"Role not assigned: {exc}", messages.ERROR)
            return
        # Point the admin form object at the canonical row so the admin
        # does not create a duplicate via its own save().
        obj.pk = user_role.pk


@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    list_display = ("user", "platform", "ip_address", "last_seen_at", "revoked_at")
    list_filter = ("platform",)
    search_fields = ("user__username", "device_id", "ip_address")


@admin.register(OTPChallenge)
class OTPChallengeAdmin(admin.ModelAdmin):
    list_display = ("phone", "purpose", "expires_at", "attempts", "used_at", "created_at")
    list_filter = ("purpose",)
    search_fields = ("phone",)


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    list_display = ("identifier", "ip_address", "successful", "created_at")
    list_filter = ("successful",)
    search_fields = ("identifier", "ip_address")
