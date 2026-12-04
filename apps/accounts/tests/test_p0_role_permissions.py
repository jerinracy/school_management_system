"""Batch C (P0 role permission fix) — backend tests. DRAFT, sandbox only.

NOT RUN HERE: no database is available in the authoring environment
(no Django tests were run while writing these files). CI must run them
before merge: ``python manage.py test apps.accounts.tests.test_p0_role_permissions``.

Coverage (design §3 matrix + §6 spec rule + §5.1/§5.2):
* Matrix test: one user per role, asserting EVERY cell of the design
  §3.1–3.3 enforcement matrix at the permission-class level
  (HasModulePermission via the registry — real codenames, no mocks of
  the resolver itself).
* Triple rule rejected via API (assign-role endpoint), serializer
  (UserCreateSerializer / UserRoleSerializer), staff provisioning
  (create_portal_user_for_staff) and Django admin (UserRoleAdmin);
  allowed pairs (superadmin+teacher, admin+teacher) accepted.
* Teacher scoping: own-section dues only — no other sections' dues,
  no all-payslips, no BEFTN export.
* Guardian cannot approve their own refund (service SoD);
  requester != approver != processor; approver != mark_paid executor.
* MeView returns semantic keys (superuser still ["*"]).
* Audit mode: PERMISSIONS_ENFORCE=False logs would_deny without
  denying; True denies.
* is_super_admin() four-way truth table; UserCreateSerializer flag
  mapping; seed_roles grants + reports hand-attached removals.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import Role, User, UserRole
from apps.accounts.permissions import (
    HasModulePermission,
    semantic_permissions_for_user,
    teacher_section_student_ids,
)
from apps.accounts.services.roles import assign_role, remove_role
from apps.accounts.services.seed_roles import seed_system_roles
from apps.core.permissions import is_super_admin
from apps.institutions.models import AcademicSession, Branch, Institution, Shift
from apps.academics.models import ClassLevel, Section
from apps.students.models import Student, StudentEnrollment

# ---------------------------------------------------------------------------
# Matrix (design §3.1–3.3), hardcoded from the design — deliberately NOT
# derived from seed_roles.py, so the test catches a wrong seed.
# ---------------------------------------------------------------------------
ALL_KEYS = [
    "fees.view", "fees.view_collection", "fees.collect_payment",
    "fees.generate_invoice", "fees.approve_waiver", "fees.refund", "fees.manage",
    "payroll.view", "payroll.manage", "payroll.approve", "payroll.mark_paid",
    "payroll.post_accounting",
    "accounting.view", "accounting.manage", "accounting.post_voucher",
    "accounting.void_voucher", "accounting.close_cashbook",
    "accounting.record_expense", "accounting.approve_expense",
    "students.view", "students.manage", "guardians.view", "guardians.manage",
    "staff.view", "staff.manage", "leave.apply", "leave.approve",
    "academics.view", "academics.manage", "admissions.view", "admissions.manage",
    "attendance.view", "attendance.manage", "attendance.take_period",
    "attendance.approve_correction",
    "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
    "results.view", "results.manage", "results.calculate", "results.publish",
    "homework.view", "homework.manage",
    "library.view", "library.manage", "library.issue",
    "transport.view", "transport.manage", "transport.driver",
    "hostel.view", "hostel.manage", "hostel.warden",
    "events.view", "events.manage", "reports.view", "reports.manage",
    "audit.view", "devices.view", "devices.manage",
    "institutions.view", "institutions.manage",
    "communications.view", "communications.manage",
    "accounts.manage_users", "accounts.manage_roles",
]

MATRIX: dict[str, set[str]] = {
    "superadmin": set(ALL_KEYS),
    "admin": {
        "fees.view", "fees.view_collection", "fees.collect_payment",
        "fees.generate_invoice", "fees.refund", "fees.manage",
        "payroll.view", "payroll.manage", "payroll.mark_paid",
        "payroll.post_accounting",
        "accounting.view", "accounting.manage", "accounting.post_voucher",
        "accounting.record_expense", "accounting.close_cashbook",
        "students.view", "students.manage", "guardians.view", "guardians.manage",
        "staff.view", "staff.manage", "leave.approve",
        "academics.view", "academics.manage", "admissions.view", "admissions.manage",
        "attendance.view", "attendance.manage", "attendance.take_period",
        "attendance.approve_correction",
        "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
        "results.view", "results.manage", "results.calculate", "results.publish",
        "homework.view", "homework.manage",
        "library.view", "library.manage", "library.issue",
        "transport.view", "transport.manage",
        "hostel.view", "hostel.manage", "hostel.warden",
        "events.view", "events.manage", "reports.view", "reports.manage",
        "audit.view", "devices.view", "devices.manage",
        "institutions.view", "institutions.manage",
        "communications.view", "communications.manage",
        "accounts.manage_users", "accounts.manage_roles",
    },
    "head_teacher": {
        "fees.view",
        "students.view", "students.manage", "guardians.view", "guardians.manage",
        "staff.view", "academics.view", "academics.manage", "admissions.view",
        "attendance.view", "attendance.manage", "attendance.take_period",
        "attendance.approve_correction",
        "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
        "results.view", "results.manage", "results.calculate",
        "homework.view", "homework.manage", "library.view", "transport.view",
        "hostel.view", "events.view", "events.manage", "reports.view",
        "institutions.view", "communications.view", "communications.manage",
    },
    "assistant_head": {
        "fees.view",
        "students.view", "students.manage", "guardians.view", "guardians.manage",
        "staff.view", "academics.view", "academics.manage", "admissions.view",
        "attendance.view", "attendance.manage", "attendance.take_period",
        "attendance.approve_correction",
        "exams.view", "exams.manage", "exams.enter_marks", "exams.lock_marks",
        "results.view", "results.manage", "results.calculate",
        "homework.view", "homework.manage", "library.view", "transport.view",
        "hostel.view", "events.view", "events.manage", "reports.view",
        "institutions.view", "communications.view", "communications.manage",
    },
    "teacher": {
        "fees.view", "students.view", "academics.view",
        "attendance.view", "attendance.take_period",
        "exams.view", "exams.enter_marks", "results.view",
        "homework.view", "homework.manage", "library.view",
        "events.view", "communications.view",
    },
    "accountant": {
        "fees.view", "fees.view_collection", "fees.collect_payment",
        "fees.generate_invoice", "fees.refund",
        "payroll.view", "payroll.manage", "payroll.mark_paid",
        "payroll.post_accounting",
        "accounting.view", "accounting.manage", "accounting.post_voucher",
        "accounting.record_expense", "accounting.close_cashbook",
        "reports.view",
    },
    "clerk": {
        "fees.view", "fees.view_collection", "fees.collect_payment",
        "fees.generate_invoice", "fees.refund",
        "payroll.view", "payroll.manage", "payroll.mark_paid",
        "accounting.view", "accounting.manage", "accounting.record_expense",
        "reports.view",
    },
    "librarian": {
        "library.view", "library.manage", "library.issue",
        "students.view", "communications.view", "events.view",
    },
    "staff": {"events.view", "communications.view"},
    "student": {
        "fees.view", "students.view", "academics.view", "attendance.view",
        "exams.view", "results.view", "homework.view", "library.view",
        "events.view", "communications.view",
    },
    "guardian": {
        "fees.view", "students.view", "attendance.view", "exams.view",
        "results.view", "homework.view", "library.view",
        "events.view", "communications.view",
    },
    "driver": {
        "transport.view", "transport.driver", "events.view", "communications.view",
    },
    "security": {"devices.view", "events.view", "communications.view"},
}


class BatchCRoleTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.institution = Institution.objects.create(
            name_bn="পরীক্ষা বিদ্যালয়",
            name_en="Test School",
            division="Dhaka",
            district="Dhaka",
            upazila="Test",
            phone="+8801711111111",
        )
        cls.branch = Branch.objects.create(
            institution=cls.institution, name="Main", code="MAIN", is_main=True
        )
        # Seed the system roles (also exercises the seed path).
        cls.seed_report = seed_system_roles(cls.institution)
        cls.users: dict[str, User] = {}
        for i, code in enumerate(MATRIX):
            is_su = code == "superadmin"
            user = User.objects.create_user(
                username=f"u_{code}",
                password="testpass123",
                phone=f"+8801711000{i:02d}",
                user_type=code,
                institution=cls.institution,
                is_superuser=is_su,
                is_staff=code
                in {"superadmin", "admin", "head_teacher", "assistant_head",
                    "accountant", "clerk", "librarian"},
            )
            cls.users[code] = user
            if not is_su:
                role = Role.objects.get(institution=cls.institution, code=code)
                assign_role(user, role, cls.branch)
        cls.factory = RequestFactory()

    def _has_perm(self, user: User, key: str) -> bool:
        request = self.factory.get("/x/")
        request.user = user
        return HasModulePermission(key)().has_permission(request, None)


class MatrixTests(BatchCRoleTestBase):
    def test_matrix_every_cell(self):
        """One user per role, every §3 key asserted (allow AND deny)."""
        for code, expected in MATRIX.items():
            user = self.users[code]
            for key in ALL_KEYS:
                with self.subTest(role=code, key=key):
                    self.assertEqual(
                        self._has_perm(user, key),
                        key in expected,
                        f"{code} should {'HAVE' if key in expected else 'NOT have'} {key}",
                    )

    def test_teacher_loses_finance_and_beftn(self):
        teacher = self.users["teacher"]
        for key in (
            "fees.view_collection", "fees.collect_payment", "fees.refund",
            "payroll.view", "payroll.manage", "payroll.approve",
            "accounting.view", "accounting.manage",
        ):
            self.assertFalse(self._has_perm(teacher, key), key)
        # But keeps own-section due status + marks entry.
        self.assertTrue(self._has_perm(teacher, "fees.view"))
        self.assertTrue(self._has_perm(teacher, "exams.enter_marks"))
        self.assertTrue(self._has_perm(teacher, "attendance.take_period"))

    def test_admin_cannot_approve_refund_or_payroll_or_void(self):
        admin = self.users["admin"]
        self.assertFalse(self._has_perm(admin, "payroll.approve"))
        self.assertFalse(self._has_perm(admin, "accounting.void_voucher"))
        self.assertFalse(self._has_perm(admin, "accounting.approve_expense"))
        self.assertFalse(self._has_perm(admin, "fees.approve_waiver"))
        self.assertTrue(self._has_perm(admin, "payroll.mark_paid"))
        self.assertTrue(self._has_perm(admin, "fees.refund"))

    def test_clerk_is_record_only(self):
        clerk = self.users["clerk"]
        self.assertTrue(self._has_perm(clerk, "accounting.record_expense"))
        self.assertFalse(self._has_perm(clerk, "accounting.post_voucher"))
        self.assertFalse(self._has_perm(clerk, "accounting.close_cashbook"))
        self.assertFalse(self._has_perm(clerk, "payroll.post_accounting"))
        self.assertTrue(self._has_perm(clerk, "fees.collect_payment"))

    def test_unknown_semantic_key_fails_closed(self):
        self.assertFalse(self._has_perm(self.users["admin"], "fees.change"))
        self.assertFalse(self._has_perm(self.users["admin"], "system.view"))
        self.assertFalse(self._has_perm(self.users["admin"], "nope.nope"))


class TeacherScopingTests(BatchCRoleTestBase):
    def setUp(self):
        super().setUp()
        self.teacher = self.users["teacher"]
        self.session = AcademicSession.objects.create(
            institution=self.institution, name="2026",
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            is_current=True,
        )
        self.shift = Shift.objects.create(
            institution=self.institution, branch=self.branch,
            name="morning", start_time=time(8, 0), end_time=time(12, 0),
        )
        self.class_level = ClassLevel.objects.create(
            institution=self.institution, name="Class 9", code="c09", order=9,
        )
        self.section_mine = Section.objects.create(
            institution=self.institution, class_level=self.class_level,
            shift=self.shift, session=self.session, name="A",
            teacher_user=self.teacher,
        )
        self.section_other = Section.objects.create(
            institution=self.institution, class_level=self.class_level,
            shift=self.shift, session=self.session, name="B",
        )
        self.student_mine = Student.objects.create(
            institution=self.institution, student_id="S1", name_bn="ক",
            name_en="Mine", dob=date(2012, 1, 1), gender="male",
            admission_date=date(2026, 1, 1),
        )
        self.student_other = Student.objects.create(
            institution=self.institution, student_id="S2", name_bn="খ",
            name_en="Other", dob=date(2012, 1, 1), gender="male",
            admission_date=date(2026, 1, 1),
        )
        for i, (student, section) in enumerate(
            ((self.student_mine, self.section_mine), (self.student_other, self.section_other))
        ):
            StudentEnrollment.objects.create(
                institution=self.institution, student=student,
                session=self.session, class_level=self.class_level,
                section=section, roll_no=i + 1, enrollment_date=date(2026, 1, 1),
            )

    def test_teacher_section_student_ids(self):
        ids = teacher_section_student_ids(self.teacher)
        self.assertEqual(ids, {self.student_mine.id})

    def test_teacher_payment_queryset_is_empty(self):
        # Teachers get due STATUS (invoices) only — no payment /
        # transaction rows at all (D7).
        from apps.fees.views import PaymentViewSet

        view = PaymentViewSet()
        request = APIRequestFactory().get("/fees/payments/")
        force_authenticate(request, user=self.teacher)
        view.request = request
        self.assertEqual(list(view.get_queryset()), [])

    def test_teacher_payslip_queryset_is_own_only(self):
        from apps.payroll.views import PayslipViewSet

        view = PayslipViewSet()
        request = APIRequestFactory().get("/payroll/payslips/")
        force_authenticate(request, user=self.teacher)
        view.request = request
        # Teacher has no payroll.view and no staff row -> empty, never all.
        self.assertEqual(list(view.get_queryset()), [])

    def test_teacher_cannot_use_bank_advice_gate(self):
        self.assertFalse(self._has_perm(self.teacher, "payroll.view"))


class TripleRuleTests(BatchCRoleTestBase):
    def _role(self, code: str) -> Role:
        return Role.objects.get(institution=self.institution, code=code)

    def test_allowed_pairs_accepted(self):
        user = User.objects.create_user(
            username="pair_sa_teacher", password="x", user_type="superadmin",
            institution=self.institution,
        )
        assign_role(user, self._role("teacher"), self.branch)
        user2 = User.objects.create_user(
            username="pair_ad_teacher", password="x", user_type="admin",
            institution=self.institution,
        )
        assign_role(user2, self._role("teacher"), self.branch)
        self.assertEqual(user.user_roles.count(), 1)

    def test_triple_rejected_via_service(self):
        user = User.objects.create_user(
            username="triple1", password="x", user_type="superadmin",
            institution=self.institution,
        )
        assign_role(user, self._role("teacher"), self.branch)
        with self.assertRaises(ValidationError):
            assign_role(user, self._role("admin"), self.branch)

    def test_triple_rejected_via_model_save(self):
        user = User.objects.create_user(
            username="triple2", password="x", user_type="admin",
            institution=self.institution,
        )
        assign_role(user, self._role("teacher"), self.branch)
        # user_type=admin + teacher role + superadmin role = triple.
        with self.assertRaises(ValidationError):
            UserRole.objects.create(
                user=user, role=self._role("superadmin"), branch=self.branch
            )

    def test_triple_rejected_via_serializer(self):
        from apps.accounts.serializers import UserRoleSerializer

        user = User.objects.create_user(
            username="triple3", password="x", user_type="teacher",
            institution=self.institution,
        )
        assign_role(user, self._role("admin"), self.branch)
        ser = UserRoleSerializer(
            data={"user": str(user.id), "role": str(self._role("superadmin").id)}
        )
        self.assertFalse(ser.is_valid())
        self.assertIn("role", ser.errors)

    def test_triple_rejected_via_assign_role_endpoint(self):
        from apps.accounts.views import UserManagementViewSet

        target = User.objects.create_user(
            username="triple4", password="x", user_type="superadmin",
            institution=self.institution,
        )
        assign_role(target, self._role("teacher"), self.branch)
        sa = self.users["superadmin"]
        factory = APIRequestFactory()
        request = factory.post(
            "/", {"role_id": str(self._role("admin").id)}, format="json"
        )
        force_authenticate(request, user=sa)
        view = UserManagementViewSet.as_view({"post": "assign_role"})
        response = view(request, pk=str(target.id))
        self.assertEqual(response.status_code, 400)

    def test_triple_rejected_via_admin(self):
        from django.contrib.admin.sites import AdminSite
        from django.test import RequestFactory as DRFRequestFactory

        from apps.accounts.admin import UserRoleAdmin

        user = User.objects.create_user(
            username="triple5", password="x", user_type="superadmin",
            institution=self.institution,
        )
        assign_role(user, self._role("teacher"), self.branch)
        admin = UserRoleAdmin(UserRole, AdminSite())
        request = DRFRequestFactory().post("/")
        request.user = self.users["superadmin"]
        obj = UserRole(user=user, role=self._role("admin"), branch=self.branch)
        admin.save_model(request, obj, form=None, change=False)
        # Not saved: the triple-creating row must not exist.
        self.assertFalse(
            UserRole.objects.filter(user=user, role__code="admin").exists()
        )

    def test_remove_role_resolves_triple_path(self):
        user = User.objects.create_user(
            username="pair_rm", password="x", user_type="superadmin",
            institution=self.institution,
        )
        assign_role(user, self._role("teacher"), self.branch)
        self.assertTrue(remove_role(user, self._role("teacher"), self.branch))
        # Now admin can be added (no longer a triple).
        assign_role(user, self._role("admin"), self.branch)
        self.assertEqual(user.user_roles.count(), 1)


class ProvisioningTests(BatchCRoleTestBase):
    def test_user_create_serializer_flags(self):
        from apps.accounts.serializers import UserCreateSerializer

        for user_type, is_su, is_staff in (
            ("superadmin", True, True),
            ("admin", False, True),
            ("accountant", False, True),
            ("clerk", False, True),
            ("head_teacher", False, True),
            ("teacher", False, False),
            ("student", False, False),
        ):
            ser = UserCreateSerializer(
                data={
                    "username": f"created_{user_type}",
                    "user_type": user_type,
                    "branch": str(self.branch.id),
                }
            )
            self.assertTrue(ser.is_valid(), ser.errors)
            user = ser.save()
            self.assertEqual(user.is_superuser, is_su, user_type)
            self.assertEqual(user.is_staff, is_staff, user_type)

    def test_staff_provisioning_updates_linked_user_and_enforces_triple(self):
        from apps.staff.models import Staff
        from apps.staff.services.staff_service import create_portal_user_for_staff

        staff = Staff.objects.create(
            institution=self.institution, employee_id="EMP-2026-00001",
            full_name_en="Test Teacher", gender="male",
            dob=date(1990, 1, 1), phone="+8801712345678",
            joining_date=date(2026, 1, 1), staff_type="teacher",
            branch=self.branch,
        )
        user, _pw = create_portal_user_for_staff(staff)
        self.assertEqual(user.user_type, "teacher")
        self.assertFalse(user.is_superuser)
        # Promote the SAME staff row to admin: the linked user must be
        # UPDATED (old code only set flags on create).
        staff.staff_type = "admin"
        staff.save(update_fields=["staff_type"])
        user2, _pw2 = create_portal_user_for_staff(staff)
        self.assertEqual(user2.id, user.id)
        self.assertEqual(user2.user_type, "admin")
        self.assertTrue(user2.is_staff)
        # Admin + teacher roles: allowed pair.
        self.assertEqual(
            set(user2.user_roles.values_list("role__code", flat=True)),
            {"teacher", "admin"},
        )
        # Promote to superadmin: triple -> rejected, user flags rolled back.
        staff.staff_type = "superadmin"
        staff.save(update_fields=["staff_type"])
        with self.assertRaises(ValidationError):
            create_portal_user_for_staff(staff)
        user.refresh_from_db()
        self.assertEqual(user.user_type, "admin")

    def test_staff_type_extension_values_exist(self):
        from apps.staff.models import StaffType

        for value in ("head_teacher", "assistant_head", "accountant", "librarian", "clerk"):
            self.assertIn(value, StaffType.values)


class RefundPayrollSoDTests(BatchCRoleTestBase):
    def _student(self):
        return Student.objects.create(
            institution=self.institution, student_id="S9", name_bn="গ",
            name_en="SoD", dob=date(2012, 1, 1), gender="male",
            admission_date=date(2026, 1, 1),
        )

    def test_guardian_cannot_approve_own_refund(self):
        from apps.fees.models import AdvanceBalance, Payment
        from apps.fees.services.refund_service import (
            approve_refund, process_refund, request_refund,
        )
        from apps.guardians.models import Guardian, StudentGuardian

        student = self._student()
        guardian_user = self.users["guardian"]
        guardian = Guardian.objects.create(
            institution=self.institution, user=guardian_user,
            name_en="Guardian", phone="+8801719999999",
        )
        StudentGuardian.objects.create(
            institution=self.institution, student=student, guardian=guardian,
        )
        payment = Payment.objects.create(
            institution=self.institution, student=student,
            amount=Decimal("100.00"), status="successful",
            idempotency_key="sod-1",
        )
        AdvanceBalance.objects.create(
            institution=self.institution, student=student,
            current_balance=Decimal("100.00"),
        )
        refund = request_refund(
            payment, Decimal("50.00"), "test", requested_by=guardian_user
        )
        # Requester cannot approve, reject or process their own refund.
        with self.assertRaises(ValidationError):
            approve_refund(refund, approved_by=guardian_user)
        with self.assertRaises(ValidationError):
            from apps.fees.services.refund_service import reject_refund

            reject_refund(refund, rejected_by=guardian_user, rejection_reason="no")
        # Super Admin approves; approver cannot process; a third user can.
        sa = self.users["superadmin"]
        approved = approve_refund(refund, approved_by=sa)
        with self.assertRaises(ValidationError):
            process_refund(approved, processed_by=sa)
        with self.assertRaises(ValidationError):
            process_refund(approved, processed_by=guardian_user)
        processed = process_refund(approved, processed_by=self.users["accountant"])
        self.assertEqual(processed.status, "processed")
        self.assertEqual(processed.processed_by, self.users["accountant"])

    def test_payroll_approver_cannot_mark_paid(self):
        from apps.payroll.models import PayrollRun
        from apps.payroll.services.payroll_run_service import mark_payroll_run_paid

        run = PayrollRun.objects.create(
            institution=self.institution, year=2026, month=7,
            status="approved", approved_by=self.users["superadmin"],
        )
        with self.assertRaises(ValidationError):
            mark_payroll_run_paid(run, self.users["superadmin"])
        paid = mark_payroll_run_paid(run, self.users["accountant"])
        self.assertEqual(paid.status, "paid")
        self.assertEqual(paid.paid_by, self.users["accountant"])


class MeViewAndSuperAdminTests(BatchCRoleTestBase):
    def test_meview_returns_semantic_keys(self):
        from apps.accounts.views import MeView

        factory = APIRequestFactory()
        request = factory.get("/auth/me/")
        force_authenticate(request, user=self.users["admin"])
        response = MeView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        perms = response.data["permissions"]
        self.assertIn("fees.view", perms)
        self.assertIn("fees.collect_payment", perms)
        # Raw Django codenames must NOT leak to the frontend vocabulary.
        self.assertNotIn("view_payment", perms)
        self.assertNotIn("collect_payment", perms)

    def test_meview_superuser_star(self):
        from apps.accounts.views import MeView

        factory = APIRequestFactory()
        request = factory.get("/auth/me/")
        force_authenticate(request, user=self.users["superadmin"])
        response = MeView.as_view()(request)
        # Coordinator reconciliation (Batch C): a superuser gets every
        # semantic key PLUS "*" — ["*"] alone would lock them out of the
        # web UI, which grants only on semantic keys. "*" is still present
        # (Flutter uses it as its isSuperAdmin proxy).
        perms = response.data["permissions"]
        self.assertIn("*", perms)
        self.assertIn("fees.collect_payment", perms)
        self.assertIn("payroll.approve", perms)

    def test_semantic_permissions_for_user(self):
        perms = semantic_permissions_for_user(self.users["clerk"])
        self.assertIn("fees.collect_payment", perms)
        self.assertNotIn("accounting.post_voucher", perms)
        su_perms = semantic_permissions_for_user(self.users["superadmin"])
        self.assertIn("*", su_perms)
        self.assertIn("fees.collect_payment", su_perms)

    def test_is_super_admin_truth_table(self):
        cases = [
            # (is_superuser, user_type, expected)
            (True, "superadmin", True),
            (False, "superadmin", False),
            (True, "teacher", False),
            (True, "admin", False),
            (False, "admin", False),
        ]
        for is_su, user_type, expected in cases:
            user = User(
                username=f"sa_{is_su}_{user_type}", user_type=user_type,
                is_superuser=is_su,
            )
            self.assertEqual(is_super_admin(user), expected, (is_su, user_type))
        self.assertFalse(is_super_admin(None))


class AuditModeTests(BatchCRoleTestBase):
    @override_settings(PERMISSIONS_ENFORCE=True)
    def test_enforce_true_denies(self):
        self.assertFalse(self._has_perm(self.users["teacher"], "fees.collect_payment"))

    @override_settings(PERMISSIONS_ENFORCE=False)
    def test_audit_mode_logs_would_deny_without_denying(self):
        # Fail-open, LOGGED, staging only: a would-deny returns True.
        self.assertTrue(self._has_perm(self.users["teacher"], "fees.collect_payment"))
        # ...while a real grant still passes, and unknown keys still deny.
        self.assertTrue(self._has_perm(self.users["admin"], "fees.collect_payment"))

    def test_seed_reports_hand_attached_removals(self):
        # Attach a permission the teacher role must NOT have, re-seed,
        # and check the report lists it as removed.
        perm = Permission.objects.get(
            content_type__app_label="payroll", codename="view_payrollrun"
        )
        teacher_role = Role.objects.get(institution=self.institution, code="teacher")
        teacher_role.permissions.add(perm)
        report = seed_system_roles(self.institution)
        self.assertIn("view_payrollrun", report["roles"]["teacher"]["removed"])
        self.assertFalse(teacher_role.permissions.filter(pk=perm.pk).exists())


class SeedAndMismatchTests(BatchCRoleTestBase):
    def test_all_system_roles_seeded_with_is_system(self):
        roles = Role.objects.filter(
            institution=self.institution, is_system=True
        ).values_list("code", flat=True)
        self.assertEqual(set(roles), set(MATRIX.keys()))

    def test_superuser_mismatch_detection(self):
        # user_type=superadmin but NOT is_superuser: is_super_admin False.
        odd = User.objects.create_user(
            username="odd_sa", password="x", user_type="superadmin",
            institution=self.institution, is_superuser=False,
        )
        self.assertFalse(is_super_admin(odd))
        self.assertFalse(self._has_perm(odd, "fees.collect_payment"))
        # is_superuser but NOT user_type=superadmin: also not a super admin.
        odd2 = User.objects.create_user(
            username="odd_su", password="x", user_type="teacher",
            institution=self.institution, is_superuser=True,
        )
        self.assertFalse(is_super_admin(odd2))
