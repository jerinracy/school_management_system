"""Staff provisioning, onboarding, and portal account services."""

import logging
import secrets
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User, UserRole, UserType
from apps.accounts.services.sms import get_sms_service
from apps.core.utils.phone import normalize_bd_phone, validate_bd_phone
from apps.institutions.models import Institution
from apps.staff.models import Department, Designation, Staff, StaffStatus, StaffType

logger = logging.getLogger(__name__)


def generate_employee_id(institution: Institution) -> str:
    """Generate sequential employee ID per institution formatted as EMP-{YEAR}-{SEQUENCE}."""
    year = timezone.now().year
    prefix = f"EMP-{year}-"

    count = Staff.all_objects.filter(
        institution=institution,
        employee_id__startswith=prefix,
    ).count()

    seq = count + 1
    while True:
        emp_id = f"{prefix}{seq:05d}"
        if not Staff.all_objects.filter(institution=institution, employee_id=emp_id).exists():
            return emp_id
        seq += 1


def create_staff(
    institution: Institution,
    full_name_en: str,
    phone: str,
    gender: str,
    dob: Any,
    joining_date: Any,
    employee_id: str = "",
    full_name_bn: str = "",
    staff_type: str = StaffType.TEACHER,
    department: Department | None = None,
    designation: Designation | None = None,
    alt_phone: str = "",
    email: str = "",
    nid: str = "",
    blood_group: str = "",
    present_address: str = "",
    permanent_address: str = "",
    photo: Any = None,
    status: str = StaffStatus.ACTIVE,
    is_mpo: bool = False,
    mpo_index_number: str = "",
    tin_number: str = "",
    emergency_contact_name: str = "",
    emergency_contact_phone: str = "",
    emergency_contact_relation: str = "",
) -> Staff:
    """Create a new staff member with normalized phone and sequential employee ID."""
    normalized_phone = normalize_bd_phone(phone)
    normalized_alt = normalize_bd_phone(alt_phone) if alt_phone else ""

    if not employee_id:
        employee_id = generate_employee_id(institution)

    staff = Staff.objects.create(
        institution=institution,
        employee_id=employee_id,
        full_name_en=full_name_en,
        full_name_bn=full_name_bn,
        staff_type=staff_type,
        department=department,
        designation=designation,
        gender=gender,
        dob=dob,
        phone=normalized_phone,
        alt_phone=normalized_alt,
        email=email,
        nid=nid,
        blood_group=blood_group,
        present_address=present_address,
        permanent_address=permanent_address,
        photo=photo,
        joining_date=joining_date,
        status=status,
        is_mpo=is_mpo,
        mpo_index_number=mpo_index_number,
        tin_number=tin_number,
        emergency_contact_name=emergency_contact_name,
        emergency_contact_phone=emergency_contact_phone,
        emergency_contact_relation=emergency_contact_relation,
    )
    return staff


# THE only place that maps Staff -> User (design §2.5). HR
# classification only — the Role's *permissions* come from the seeded
# system-role sets, never from this table. is_staff=True for the five
# leadership/finance types fixes the old IsAccountantOrAdmin gap; the
# new registry gates must not depend on is_staff (they do not).
STAFF_TYPE_TO_USER: dict[str, tuple[str, bool, bool, str, str]] = {
    StaffType.SUPERADMIN: (UserType.SUPERADMIN, True, True, "superadmin", "Super Admin"),
    StaffType.ADMIN: (UserType.ADMIN, False, True, "admin", "Institution Admin"),
    StaffType.TEACHER: (UserType.TEACHER, False, False, "teacher", "Teacher"),
    StaffType.HEAD_TEACHER: (
        UserType.HEAD_TEACHER, False, True, "head_teacher", "Head Teacher",
    ),
    StaffType.ASSISTANT_HEAD: (
        UserType.ASSISTANT_HEAD, False, True, "assistant_head", "Assistant Head Teacher",
    ),
    StaffType.ACCOUNTANT: (
        UserType.ACCOUNTANT, False, True, "accountant", "Accountant",
    ),
    StaffType.CLERK: (UserType.CLERK, False, True, "clerk", "Clerk"),
    StaffType.LIBRARIAN: (
        UserType.LIBRARIAN, False, True, "librarian", "Librarian",
    ),
}


def _resolve_staff_role_and_user_type(staff_type: str) -> tuple[str, bool, bool, str, str]:
    """Helper to map staff_type to UserType and Role definitions."""
    return STAFF_TYPE_TO_USER.get(
        staff_type, (UserType.STAFF, False, False, "staff", "Staff")
    )


def create_portal_user_for_staff(
    staff: Staff,
    username: str | None = None,
    password: str | None = None,
) -> tuple[User, str]:
    """Provision a login account for the staff member and send access credentials via SMS."""
    final_password = password.strip() if password and password.strip() else secrets.token_urlsafe(8)
    chosen_username = (
        username.strip() if username and username.strip() else (staff.employee_id or staff.phone)
    )
    user_type, is_su, is_st, role_code, role_name = _resolve_staff_role_and_user_type(
        staff.staff_type
    )

    with transaction.atomic():
        if staff.user:
            user = staff.user
            if chosen_username and user.username != chosen_username:
                user.username = chosen_username
            if chosen_username and validate_bd_phone(chosen_username):
                norm_phone = normalize_bd_phone(chosen_username)
                user.phone = norm_phone
                if staff.phone != norm_phone:
                    staff.phone = norm_phone
                    staff.save(update_fields=["phone"])
            user.set_password(final_password)
            user.must_change_password = False
            user.institution = staff.institution
            # Batch C §1.2/§2.3.2: UPDATE an already-linked user instead
            # of only creating. Staff and User used to drift (a teacher
            # promoted to admin kept user_type=teacher and the old
            # flags). user_type / is_superuser / is_staff are set from
            # the same mapping as for a new user, in this transaction.
            user.user_type = user_type
            user.is_superuser = is_su
            user.is_staff = is_st
            user.save()
        else:
            user, _ = User.objects.get_or_create(
                phone=staff.phone,
                institution=staff.institution,
                defaults={
                    "username": chosen_username,
                    "full_name": staff.full_name_en[:150],
                    "email": staff.email,
                    "user_type": user_type,
                    "is_superuser": is_su,
                    "is_staff": is_st,
                },
            )
            if user.username != chosen_username and chosen_username:
                user.username = chosen_username
            if chosen_username and validate_bd_phone(chosen_username):
                norm_phone = normalize_bd_phone(chosen_username)
                user.phone = norm_phone
                if staff.phone != norm_phone:
                    staff.phone = norm_phone
                    staff.save(update_fields=["phone"])
            user.set_password(final_password)
            user.must_change_password = False
            user.institution = staff.institution
            user.save()

            staff.user = user
            staff.save(update_fields=["user"])

        from apps.accounts.services.roles import assign_role as assign_role_service
        from apps.accounts.services.seed_roles import ensure_system_role_permissions

        role, created = Role.objects.get_or_create(
            institution=staff.institution,
            code=role_code,
            defaults={"name": role_name, "is_system": True},
        )
        if created:
            # Fresh system role: apply its intended permission set now.
            ensure_system_role_permissions(role)
        # Single writer (design §6): enforces the all-three spec rule.
        # The old blanket grant of view_student / view_subject /
        # view_routineslot to EVERY staff role regardless of type is
        # deleted — it was inert before Batch C and would be wrong now.
        assign_role_service(
            user, role, branch=getattr(staff, "branch", None)
        )

    # Deliver SMS
    inst_name = getattr(staff.institution, "name_en", "School")
    msg = (
        f"Your {inst_name} Staff Account is ready. "
        f"Login: {user.username} | Password: {final_password}"
    )
    try:
        get_sms_service().send_sms(staff.phone, msg)
    except Exception as exc:  # pragma: no cover
        logger.warning("Failed to dispatch staff credentials SMS: %s", exc)

    return user, final_password
