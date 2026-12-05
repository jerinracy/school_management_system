"""Tests for Phase B: Role-configurable attendance rules, proxy bonus, force-not-late, and payslip make-payment."""

from datetime import date, time
from decimal import Decimal

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import (
    ClassLevel,
    Period,
    RoutineSlot,
    Section,
    Subject,
    SubstituteAssignment,
    Weekday,
)
from apps.accounts.models import UserType
from apps.accounts.test_helpers import make_user
from apps.attendance.models import AttendanceStatus, DailyAttendance
from apps.audit.models import AuditLog
from apps.institutions.models import AcademicSession, Branch, Institution, Shift
from apps.payroll.models import (
    PayrollAttendanceRule,
    PayrollRun,
    PayrollRunStatus,
    Payslip,
    SalaryPaymentMethod,
    StaffSalaryProfile,
)
from apps.payroll.services.payroll_calculator import (
    calculate_payslip_breakdown,
    get_staff_monthly_attendance_summary,
)
from apps.staff.models import (
    LeaveRequest,
    LeaveRequestStatus,
    LeaveType,
    Staff,
    StaffStatus,
    StaffType,
)


@pytest.fixture
def phase_b_setup(db: None) -> dict:
    inst = Institution.objects.create(name_en="Phase B School", name_bn="ফেজ বি স্কুল")
    branch = Branch.objects.create(institution=inst, name="Main")
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date="2026-01-01",
        end_date="2026-12-31",
        is_current=True,
    )
    shift = Shift.objects.create(
        institution=inst,
        branch=branch,
        name="Morning",
        start_time=time(8, 0),
        end_time=time(13, 0),
    )

    admin_user = make_user(
        username="pb_admin",
        role="admin",
        institution=inst,
        user_type=UserType.ADMIN,
        permissions=[
            "view_payrollrun",
            "change_payrollrun",
            "mark_payroll_paid",
            "view_payslip",
            "view_dailyattendance",
            "change_dailyattendance",
            "change_attendancepolicy",
        ],
        phone="+8801722000111",
    )
    teacher_user = make_user(
        username="pb_teacher",
        role="teacher",
        institution=inst,
        user_type=UserType.TEACHER,
        phone="+8801722000222",
    )
    teacher = Staff.objects.create(
        institution=inst,
        user=teacher_user,
        employee_id="EMP-T-01",
        full_name_en="Kamal Uddin",
        full_name_bn="কামাল উদ্দিন",
        staff_type=StaffType.TEACHER,
        dob=date(1990, 1, 1),
        joining_date=date(2025, 1, 1),
        status=StaffStatus.ACTIVE,
        phone="+8801722000222",
    )
    assistant = Staff.objects.create(
        institution=inst,
        employee_id="EMP-A-01",
        full_name_en="Rafiq Mia",
        full_name_bn="রফিক মিয়া",
        staff_type=StaffType.CLERK,
        dob=date(1992, 1, 1),
        joining_date=date(2025, 1, 1),
        status=StaffStatus.ACTIVE,
        phone="+8801722000333",
    )

    teacher_profile = StaffSalaryProfile.objects.create(
        institution=inst,
        staff=teacher,
        basic_salary=Decimal("26000.00"),
        effective_from=date(2026, 1, 1),
    )
    assistant_profile = StaffSalaryProfile.objects.create(
        institution=inst,
        staff=assistant,
        basic_salary=Decimal("13000.00"),
        effective_from=date(2026, 1, 1),
    )

    return {
        "inst": inst,
        "branch": branch,
        "session": session,
        "shift": shift,
        "admin_user": admin_user,
        "teacher_user": teacher_user,
        "teacher": teacher,
        "assistant": assistant,
        "teacher_profile": teacher_profile,
        "assistant_profile": assistant_profile,
    }


@pytest.mark.django_db
def test_role_based_late_allowance_paid_leave_and_proxy_bonus(phase_b_setup: dict) -> None:
    inst = phase_b_setup["inst"]
    teacher = phase_b_setup["teacher"]
    assistant = phase_b_setup["assistant"]

    # Configure different rules per role
    teacher_rule = PayrollAttendanceRule.objects.create(
        institution=inst,
        staff_type=StaffType.TEACHER,
        late_threshold=3,  # 2 free lates; 3rd late = 1 penalty
        late_penalty_amount=Decimal("500.00"),
        absent_penalty_amount=Decimal("1000.00"),
        proxy_bonus_amount=Decimal("300.00"),
    )
    assistant_rule = PayrollAttendanceRule.objects.create(
        institution=inst,
        staff_type=StaffType.CLERK,
        late_threshold=3,
        late_penalty_amount=Decimal("200.00"),
        absent_penalty_amount=Decimal("400.00"),
        proxy_bonus_amount=Decimal("0.00"),
    )

    # 2 late days + 1 paid leave + 1 on-time present -> 0 penalty!
    DailyAttendance.objects.create(
        institution=inst,
        user_type="staff",
        staff=teacher,
        date=date(2026, 3, 1),
        status=AttendanceStatus.PRESENT,
    )
    DailyAttendance.objects.create(
        institution=inst,
        user_type="staff",
        staff=teacher,
        date=date(2026, 3, 2),
        status=AttendanceStatus.LATE,
    )
    DailyAttendance.objects.create(
        institution=inst,
        user_type="staff",
        staff=teacher,
        date=date(2026, 3, 3),
        status=AttendanceStatus.LATE,
    )
    casual_leave = LeaveType.objects.create(
        institution=inst, name="Casual Leave", code="CL", is_paid=True
    )
    LeaveRequest.objects.create(
        institution=inst,
        session=phase_b_setup["session"],
        staff=teacher,
        leave_type=casual_leave,
        start_date=date(2026, 3, 4),
        end_date=date(2026, 3, 4),
        days_count=1,
        status=LeaveRequestStatus.APPROVED,
    )

    summary_2_late = get_staff_monthly_attendance_summary(inst, teacher, 2026, 3)
    assert summary_2_late["late_days"] == 2
    assert summary_2_late["paid_leave_days"] == Decimal("1.0")
    bd_2_late = calculate_payslip_breakdown(
        phase_b_setup["teacher_profile"], 26, summary_2_late, attendance_rule=teacher_rule
    )
    assert bd_2_late["absence_deduction_amount"] == Decimal("0.00")
    assert bd_2_late["net_payable"] == Decimal("26000.00")

    # Add 3rd late day + 2 proxy classes -> 500 penalty + 600 proxy bonus
    DailyAttendance.objects.create(
        institution=inst,
        user_type="staff",
        staff=teacher,
        date=date(2026, 3, 5),
        status=AttendanceStatus.LATE,
    )
    cls = ClassLevel.objects.create(institution=inst, name="Class 5", code="C5", order=5)
    sec = Section.objects.create(
        institution=inst,
        class_level=cls,
        session=phase_b_setup["session"],
        shift=phase_b_setup["shift"],
        name="A",
    )
    subj = Subject.objects.create(institution=inst, name_en="Math", name_bn="গণিত", code="M5")
    period = Period.objects.create(
        institution=inst,
        shift=phase_b_setup["shift"],
        name="1st Period",
        start_time=time(8, 0),
        end_time=time(8, 45),
        order=1,
    )
    slot = RoutineSlot.objects.create(
        institution=inst,
        section=sec,
        subject=subj,
        weekday=Weekday.SUNDAY,
        period=period,
    )
    SubstituteAssignment.objects.create(
        institution=inst, routine_slot=slot, slot_date=date(2026, 3, 8), substitute_staff=teacher
    )
    SubstituteAssignment.objects.create(
        institution=inst, routine_slot=slot, slot_date=date(2026, 3, 15), substitute_staff=teacher
    )

    summary_3_late = get_staff_monthly_attendance_summary(inst, teacher, 2026, 3)
    bd_3_late = calculate_payslip_breakdown(
        phase_b_setup["teacher_profile"], 26, summary_3_late, attendance_rule=teacher_rule
    )
    assert bd_3_late["absence_deduction_amount"] == Decimal("500.00")
    assert bd_3_late["proxy_count"] == 2
    assert bd_3_late["proxy_bonus_amount"] == Decimal("600.00")
    assert bd_3_late["net_payable"] == Decimal("26100.00")

    # Office assistant with 3 lates + 1 absent uses assistant_rule (200 + 400 = 600)
    for d in (1, 2, 3):
        DailyAttendance.objects.create(
            institution=inst,
            user_type="staff",
            staff=assistant,
            date=date(2026, 3, d),
            status=AttendanceStatus.LATE,
        )
    DailyAttendance.objects.create(
        institution=inst,
        user_type="staff",
        staff=assistant,
        date=date(2026, 3, 4),
        status=AttendanceStatus.ABSENT,
    )
    asst_summary = get_staff_monthly_attendance_summary(inst, assistant, 2026, 3)
    asst_bd = calculate_payslip_breakdown(
        phase_b_setup["assistant_profile"], 26, asst_summary, attendance_rule=assistant_rule
    )
    assert asst_bd["absence_deduction_amount"] == Decimal("600.00")
    assert asst_bd["net_payable"] == Decimal("12400.00")


@pytest.mark.django_db
def test_admin_force_not_late_override_and_payslip_make_payment(phase_b_setup: dict) -> None:
    inst = phase_b_setup["inst"]
    teacher = phase_b_setup["teacher"]

    late_rec = DailyAttendance.objects.create(
        institution=inst,
        user_type="staff",
        staff=teacher,
        date=date(2026, 4, 2),
        status=AttendanceStatus.LATE,
        minutes_late=15,
    )

    client = APIClient()
    # Non-admin teacher is forbidden from waive-late
    client.force_authenticate(user=phase_b_setup["teacher_user"])
    res_denied = client.post(
        f"/api/v1/attendance/daily/{late_rec.id}/waive-late/",
        {"reason": "Traffic"},
        format="json",
    )
    assert res_denied.status_code == status.HTTP_403_FORBIDDEN

    # Admin overrides late -> present
    client.force_authenticate(user=phase_b_setup["admin_user"])
    res_ok = client.post(
        f"/api/v1/attendance/daily/{late_rec.id}/waive-late/",
        {"reason": "Approved official duty delay"},
        format="json",
    )
    assert res_ok.status_code == status.HTTP_200_OK
    late_rec.refresh_from_db()
    assert late_rec.status == AttendanceStatus.PRESENT
    assert late_rec.late_overridden is True
    assert AuditLog.objects.filter(
        target_model="DailyAttendance", target_object_id=str(late_rec.id)
    ).exists()

    # Individual Payslip Make Payment
    run = PayrollRun.objects.create(
        institution=inst,
        month=4,
        year=2026,
        status=PayrollRunStatus.APPROVED,
    )
    payslip = Payslip.objects.create(
        institution=inst,
        payroll_run=run,
        staff=teacher,
        basic_salary=Decimal("26000.00"),
        gross_earnings=Decimal("26000.00"),
        absence_deduction_amount=Decimal("500.00"),
        total_deductions=Decimal("500.00"),
        net_payable=Decimal("25500.00"),
    )

    pay_res = client.post(
        f"/api/v1/payroll/payslips/{payslip.id}/make-payment/",
        {
            "amount": "25500.00",
            "payment_method": SalaryPaymentMethod.BANK_TRANSFER,
            "payment_reference": "SAL-2026-04-01",
            "payment_date": "2026-04-30",
            "notes": "April salary disbursed",
        },
        format="json",
    )
    assert pay_res.status_code == status.HTTP_200_OK
    assert pay_res.data["is_paid"] is True
    assert Decimal(pay_res.data["paid_amount"]) == Decimal("25500.00")
    assert pay_res.data["payment_reference"] == "SAL-2026-04-01"

    run.refresh_from_db()
    assert run.status == PayrollRunStatus.PAID
