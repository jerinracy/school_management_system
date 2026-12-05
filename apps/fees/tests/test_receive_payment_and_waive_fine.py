"""Tests for Phase A: Bank/partial payment fields, waive-fine with mandatory note, and online/bank channel filter."""

from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import UserType
from apps.accounts.test_helpers import make_user
from apps.audit.models import AuditLog
from apps.fees.models import (
    Invoice,
    InvoiceStatus,
    InvoiceType,
    Payment,
    PaymentMethod,
    PaymentStatus,
)
from apps.institutions.models import AcademicSession, Institution
from apps.students.models import Student


@pytest.fixture
def receive_payment_setup(db: None) -> dict:
    inst = Institution.objects.create(name_en="Receive Pay School", name_bn="রিসিভ পে স্কুল")
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date="2026-01-01",
        end_date="2026-12-31",
        is_current=True,
    )

    accountant = make_user(
        username="accountant_rp",
        role="accountant_rp",
        institution=inst,
        phone="+8801711000111",
        user_type=UserType.STAFF,
        permissions=[
            "view_invoice",
            "view_payment",
            "view_collection",
            "collect_payment",
        ],
    )

    student = Student.objects.create(
        institution=inst,
        student_id="STU-RP-001",
        name_en="Nadia Islam",
        name_bn="নাদিয়া ইসলাম",
        admission_date="2026-01-01",
        dob="2012-05-10",
    )

    student_user = make_user(
        username="student_rp",
        institution=inst,
        phone="+8801711000222",
        user_type=UserType.STUDENT,
    )

    invoice = Invoice.objects.create(
        institution=inst,
        invoice_number="INV-2026-900001",
        student=student,
        session=session,
        invoice_type=InvoiceType.MONTHLY,
        title="March 2026 Tuition",
        billing_month=3,
        billing_year=2026,
        subtotal_amount=Decimal("2000.00"),
        waiver_amount=Decimal("0.00"),
        fine_amount=Decimal("200.00"),
        total_payable=Decimal("2200.00"),
        paid_amount=Decimal("0.00"),
        due_amount=Decimal("2200.00"),
        status=InvoiceStatus.ISSUED,
        issue_date=date(2026, 3, 1),
        due_date=date(2026, 3, 10),
    )

    return {
        "inst": inst,
        "session": session,
        "accountant": accountant,
        "student": student,
        "student_user": student_user,
        "invoice": invoice,
    }


@pytest.mark.django_db
def test_partial_and_full_bank_payment_persists_bank_fields(receive_payment_setup: dict) -> None:
    client = APIClient()
    client.force_authenticate(user=receive_payment_setup["accountant"])
    student = receive_payment_setup["student"]
    invoice = receive_payment_setup["invoice"]

    # 1. Partial bank payment (1000 out of 2200)
    resp1 = client.post(
        "/api/v1/fees/payments/counter/",
        {
            "student_id": str(student.id),
            "invoice_id": str(invoice.id),
            "amount": "1000.00",
            "payment_method": PaymentMethod.BANK,
            "bank_name": "Dutch-Bangla Bank",
            "branch_name": "Motijheel",
            "bank_receipt_number": "DBBL-REC-1001",
            "paid_by_name": "Tariq Islam",
            "payment_date": "2026-03-12",
            "notes": "Partial bank deposit",
        },
        format="json",
    )
    assert resp1.status_code == status.HTTP_201_CREATED
    assert resp1.data["bank_name"] == "Dutch-Bangla Bank"
    assert resp1.data["branch_name"] == "Motijheel"
    assert resp1.data["bank_receipt_number"] == "DBBL-REC-1001"
    assert resp1.data["paid_by_name"] == "Tariq Islam"
    assert resp1.data["display_channel"] == "Bank"

    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.PARTIALLY_PAID
    assert invoice.paid_amount == Decimal("1000.00")
    assert invoice.due_amount == Decimal("1200.00")

    # 2. Remaining payment (1200) settles invoice to PAID
    resp2 = client.post(
        "/api/v1/fees/payments/counter/",
        {
            "student_id": str(student.id),
            "invoice_id": str(invoice.id),
            "amount": "1200.00",
            "payment_method": PaymentMethod.BANK,
            "bank_name": "Dutch-Bangla Bank",
            "branch_name": "Motijheel",
            "bank_receipt_number": "DBBL-REC-1002",
            "paid_by_name": "Tariq Islam",
            "notes": "Final bank deposit",
        },
        format="json",
    )
    assert resp2.status_code == status.HTTP_201_CREATED
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.PAID
    assert invoice.due_amount == Decimal("0.00")


@pytest.mark.django_db
def test_waive_fine_requires_note_and_updates_invoice_and_audit(
    receive_payment_setup: dict,
) -> None:
    client = APIClient()
    invoice = receive_payment_setup["invoice"]

    # Unauthorized student cannot waive fine
    client.force_authenticate(user=receive_payment_setup["student_user"])
    res_denied = client.post(
        f"/api/v1/fees/invoices/{invoice.id}/waive-fine/",
        {"reason": "Please remove"},
        format="json",
    )
    assert res_denied.status_code == status.HTTP_403_FORBIDDEN

    # Blank reason rejected with 400
    client.force_authenticate(user=receive_payment_setup["accountant"])
    res_blank = client.post(
        f"/api/v1/fees/invoices/{invoice.id}/waive-fine/",
        {"reason": "   "},
        format="json",
    )
    assert res_blank.status_code == status.HTTP_400_BAD_REQUEST

    # Valid reason removes penalty and writes AuditLog
    res_ok = client.post(
        f"/api/v1/fees/invoices/{invoice.id}/waive-fine/",
        {"reason": "Principal approved medical grace"},
        format="json",
    )
    assert res_ok.status_code == status.HTTP_200_OK
    assert Decimal(res_ok.data["fine_amount"]) == Decimal("0.00")
    assert Decimal(res_ok.data["fine_waived_amount"]) == Decimal("200.00")
    assert Decimal(res_ok.data["total_payable"]) == Decimal("2000.00")
    assert Decimal(res_ok.data["due_amount"]) == Decimal("2000.00")
    assert res_ok.data["fine_waive_reason"] == "Principal approved medical grace"

    assert AuditLog.objects.filter(
        target_model="Invoice",
        target_object_id=str(invoice.id),
    ).exists()


@pytest.mark.django_db
def test_payment_channel_filter_online_or_bank(receive_payment_setup: dict) -> None:
    inst = receive_payment_setup["inst"]
    student = receive_payment_setup["student"]
    invoice = receive_payment_setup["invoice"]
    now = timezone.now()

    Payment.objects.create(
        institution=inst,
        student=student,
        invoice=invoice,
        payment_method=PaymentMethod.SSLCOMMERZ,
        amount=Decimal("500.00"),
        status=PaymentStatus.SUCCESSFUL,
        transaction_id="SSL-TRX-1",
        idempotency_key="KEY-SSL-1",
        payment_date=now,
        completed_at=now,
    )
    Payment.objects.create(
        institution=inst,
        student=student,
        invoice=invoice,
        payment_method=PaymentMethod.BANK,
        amount=Decimal("500.00"),
        status=PaymentStatus.SUCCESSFUL,
        bank_name="Sonali Bank",
        bank_receipt_number="SB-001",
        idempotency_key="KEY-BANK-1",
        payment_date=now,
        completed_at=now,
    )
    Payment.objects.create(
        institution=inst,
        student=student,
        invoice=invoice,
        payment_method=PaymentMethod.CASH,
        amount=Decimal("500.00"),
        status=PaymentStatus.SUCCESSFUL,
        idempotency_key="KEY-CASH-1",
        payment_date=now,
        completed_at=now,
    )

    client = APIClient()
    client.force_authenticate(user=receive_payment_setup["accountant"])
    res = client.get("/api/v1/fees/payments/?channel=online_or_bank")
    assert res.status_code == status.HTTP_200_OK
    results = res.data["results"]
    assert len(results) == 2
    channels = {r["display_channel"] for r in results}
    assert channels == {"Online", "Bank"}


@pytest.mark.django_db
def test_previous_month_unpaid_carries_forward_with_penalty_and_no_n_plus_1(
    receive_payment_setup: dict,
    django_assert_num_queries,
) -> None:
    from datetime import time as dt_time

    from apps.academics.models import ClassLevel, Section
    from apps.fees.models import (
        FeeHead,
        FeeStructure,
        FeeStructureItem,
        FeeType,
        FineRule,
        FineType,
        RecurrenceType,
    )
    from apps.fees.services.invoice_service import generate_single_student_invoice
    from apps.institutions.models import Branch, Shift
    from apps.students.models import EnrollmentStatus, StudentEnrollment

    inst = receive_payment_setup["inst"]
    session = receive_payment_setup["session"]
    student = receive_payment_setup["student"]
    branch = Branch.objects.create(institution=inst, name="Main")
    shift = Shift.objects.create(
        institution=inst,
        branch=branch,
        name="Day",
        start_time=dt_time(8, 0),
        end_time=dt_time(13, 0),
    )
    cls = ClassLevel.objects.create(institution=inst, name="Class 2", code="C2", order=2)
    sec = Section.objects.create(
        institution=inst, class_level=cls, session=session, shift=shift, name="A"
    )
    enr = StudentEnrollment.objects.create(
        institution=inst,
        student=student,
        session=session,
        class_level=cls,
        section=sec,
        roll_no=1,
        enrollment_date=date(2026, 1, 1),
        status=EnrollmentStatus.ACTIVE,
    )
    fh = FeeHead.objects.create(
        institution=inst,
        code="TUITION",
        name_en="Tuition",
        name_bn="বেতন",
        fee_type=FeeType.TUITION,
        recurrence=RecurrenceType.MONTHLY,
    )
    fs = FeeStructure.objects.create(
        institution=inst, session=session, class_level=cls, name="Class 2 Monthly"
    )
    FeeStructureItem.objects.create(
        institution=inst, fee_structure=fs, fee_head=fh, amount=Decimal("1000.00")
    )
    rule = FineRule.objects.create(
        institution=inst,
        name="Late Fine 100",
        fine_type=FineType.FIXED,
        grace_period_days=0,
        amount=Decimal("100.00"),
        is_active=True,
    )

    # Clear fixture invoice and create an overdue Month 11 invoice (1000.00, 0 fine so far)
    prev_inv = receive_payment_setup["invoice"]
    prev_inv.delete()
    nov_inv = Invoice.objects.create(
        institution=inst,
        invoice_number="INV-2026-800001",
        student=student,
        enrollment=enr,
        session=session,
        invoice_type=InvoiceType.MONTHLY,
        title="Nov Tuition",
        billing_month=11,
        billing_year=2026,
        subtotal_amount=Decimal("1000.00"),
        waiver_amount=Decimal("0.00"),
        fine_amount=Decimal("0.00"),
        total_payable=Decimal("1000.00"),
        paid_amount=Decimal("0.00"),
        due_amount=Decimal("1000.00"),
        status=InvoiceStatus.ISSUED,
        issue_date=date(2026, 11, 1),
        due_date=date(2026, 11, 10),
        fine_rule=rule,
    )

    # Generate Month 12 invoice -> should carry forward Nov 1000 + 100 penalty
    dec_inv = generate_single_student_invoice(
        student=student,
        session=session,
        invoice_type=InvoiceType.MONTHLY,
        billing_month=12,
        billing_year=2026,
        fee_structure=fs,
        issue_date=date(2026, 12, 1),
        due_date=date(2026, 12, 10),
        as_issued=True,
        fine_rule=rule,
    )
    nov_inv.refresh_from_db()
    assert nov_inv.status == InvoiceStatus.CANCELLED
    assert "Carried forward" in nov_inv.cancellation_reason
    assert dec_inv.subtotal_amount == Decimal("2000.00")
    assert dec_inv.fine_amount == Decimal("100.00")
    assert dec_inv.total_payable == Decimal("2100.00")

    # Verify filter by billing_month, class_level, section + no N+1 queries
    client = APIClient()
    client.force_authenticate(user=receive_payment_setup["accountant"])
    res_dec = client.get(
        f"/api/v1/fees/invoices/?billing_month=12&class_level={cls.id}&section={sec.id}"
    )
    assert res_dec.status_code == status.HTTP_200_OK
    assert len(res_dec.data["results"]) == 1
    assert res_dec.data["results"][0]["invoice_number"] == dec_inv.invoice_number

    # Constant query count check (no N+1)
    with django_assert_num_queries(6):
        r1 = client.get("/api/v1/fees/invoices/")
        assert r1.status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_fee_structure_penalty_config_and_sync_arrears_endpoint(
    receive_payment_setup: dict,
) -> None:
    from datetime import time as dt_time

    from apps.academics.models import ClassLevel, Section
    from apps.fees.models import FeeStructure
    from apps.institutions.models import Branch, Shift
    from apps.students.models import EnrollmentStatus, StudentEnrollment

    inst = receive_payment_setup["inst"]
    session = receive_payment_setup["session"]
    student = receive_payment_setup["student"]
    accountant = receive_payment_setup["accountant"]
    accountant.is_superuser = True
    accountant.save(update_fields=["is_superuser"])

    branch = Branch.objects.create(institution=inst, name="Main2")
    shift = Shift.objects.create(
        institution=inst,
        branch=branch,
        name="Day2",
        start_time=dt_time(8, 0),
        end_time=dt_time(13, 0),
    )
    cls = ClassLevel.objects.create(institution=inst, name="Class 3", code="C3", order=3)
    sec = Section.objects.create(
        institution=inst, class_level=cls, session=session, shift=shift, name="A"
    )
    enr = StudentEnrollment.objects.create(
        institution=inst,
        student=student,
        session=session,
        class_level=cls,
        section=sec,
        roll_no=2,
        enrollment_date=date(2026, 1, 1),
        status=EnrollmentStatus.ACTIVE,
    )
    fs = FeeStructure.objects.create(
        institution=inst,
        session=session,
        class_level=cls,
        name="Class 3 Monthly",
        late_fee_amount=Decimal("0.00"),
        grace_period_days=0,
    )

    client = APIClient()
    client.force_authenticate(user=accountant)

    # Configure fixed overdue penalty on FeeStructure
    patch_res = client.patch(
        f"/api/v1/fees/structures/{fs.id}/",
        {"late_fee_amount": "150.00", "grace_period_days": 0},
        format="json",
    )
    assert patch_res.status_code == status.HTTP_200_OK
    assert Decimal(patch_res.data["late_fee_amount"]) == Decimal("150.00")

    # Existing Nov (unpaid, overdue, no fine_rule) + existing Dec invoice
    receive_payment_setup["invoice"].delete()
    nov_inv = Invoice.objects.create(
        institution=inst,
        invoice_number="INV-2026-700001",
        student=student,
        enrollment=enr,
        session=session,
        invoice_type=InvoiceType.MONTHLY,
        title="Nov Tuition",
        billing_month=11,
        billing_year=2026,
        subtotal_amount=Decimal("1000.00"),
        total_payable=Decimal("1000.00"),
        due_amount=Decimal("1000.00"),
        status=InvoiceStatus.ISSUED,
        issue_date=date(2026, 11, 1),
        due_date=date(2026, 11, 10),
    )
    dec_inv = Invoice.objects.create(
        institution=inst,
        invoice_number="INV-2026-700002",
        student=student,
        enrollment=enr,
        session=session,
        invoice_type=InvoiceType.MONTHLY,
        title="Dec Tuition",
        billing_month=12,
        billing_year=2026,
        subtotal_amount=Decimal("1000.00"),
        total_payable=Decimal("1000.00"),
        due_amount=Decimal("1000.00"),
        status=InvoiceStatus.ISSUED,
        issue_date=date(2026, 12, 1),
        due_date=date(2026, 12, 20),
    )

    sync_res = client.post(
        "/api/v1/fees/invoices/sync-overdue-and-arrears/",
        {"billing_month": 12, "billing_year": 2026},
        format="json",
    )
    assert sync_res.status_code == status.HTTP_200_OK
    assert sync_res.data["fines_updated"] >= 1
    assert sync_res.data["arrears_rolled"] == 1

    nov_inv.refresh_from_db()
    dec_inv.refresh_from_db()
    assert nov_inv.status == InvoiceStatus.CANCELLED
    assert dec_inv.subtotal_amount == Decimal("2000.00")
    assert dec_inv.fine_amount == Decimal("150.00")
    assert dec_inv.total_payable == Decimal("2150.00")


@pytest.mark.django_db
def test_auto_sync_and_unpaid_status_and_roll_search(
    receive_payment_setup: dict,
) -> None:
    from datetime import time as dt_time

    from apps.academics.models import ClassLevel, Section
    from apps.fees.models import (
        FeeHead,
        FeeStructure,
        FeeStructureItem,
        FeeType,
        RecurrenceType,
    )
    from apps.institutions.models import Branch, Shift
    from apps.students.models import EnrollmentStatus, StudentEnrollment

    inst = receive_payment_setup["inst"]
    session = receive_payment_setup["session"]
    student = receive_payment_setup["student"]
    accountant = receive_payment_setup["accountant"]
    receive_payment_setup["invoice"].delete()

    branch = Branch.objects.create(institution=inst, name="Main3")
    shift = Shift.objects.create(
        institution=inst,
        branch=branch,
        name="Day3",
        start_time=dt_time(8, 0),
        end_time=dt_time(13, 0),
    )
    cls = ClassLevel.objects.create(institution=inst, name="Class 4", code="C4", order=4)
    sec = Section.objects.create(
        institution=inst, class_level=cls, session=session, shift=shift, name="B"
    )
    StudentEnrollment.objects.create(
        institution=inst,
        student=student,
        session=session,
        class_level=cls,
        section=sec,
        roll_no=77,
        enrollment_date=date(2026, 1, 1),
        status=EnrollmentStatus.ACTIVE,
    )
    fh = FeeHead.objects.create(
        institution=inst,
        code="TUI4",
        name_en="Tuition",
        name_bn="বেতন",
        fee_type=FeeType.TUITION,
        recurrence=RecurrenceType.MONTHLY,
    )
    fs = FeeStructure.objects.create(
        institution=inst,
        session=session,
        class_level=cls,
        name="Class 4 Monthly",
        late_fee_amount=Decimal("50.00"),
    )
    FeeStructureItem.objects.create(
        institution=inst, fee_structure=fs, fee_head=fh, amount=Decimal("1200.00")
    )

    client = APIClient()
    client.force_authenticate(user=accountant)
    res = client.get("/api/v1/fees/invoices/?auto_sync=true&status=unpaid&search=77")
    assert res.status_code == status.HTTP_200_OK
    assert len(res.data["results"]) == 1
    assert Decimal(res.data["results"][0]["due_amount"]) == Decimal("1200.00")
    assert res.data["results"][0]["roll_number"] == "77"
