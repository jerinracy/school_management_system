"""Invoice creation, bulk generation, deduplication, and lifecycle management."""

import calendar
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.academics.models import ClassLevel
from apps.fees.models import (
    FeeHead,
    FeeStructure,
    FeeType,
    FineRule,
    FineType,
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    InvoiceType,
    RecurrenceType,
    StudentFeeAssignment,
)
from apps.fees.services.fine_service import apply_invoice_fine
from apps.fees.services.invoice_number_service import get_next_invoice_number
from apps.fees.services.waiver_service import calculate_applicable_waiver
from apps.institutions.models import AcademicSession, Institution
from apps.students.models import EnrollmentStatus, Student, StudentEnrollment


def _check_duplicate_invoice(
    institution: Institution,
    student: Student,
    session: AcademicSession,
    invoice_type: str,
    billing_year: int,
    billing_month: int | None,
) -> None:
    """Ensure student does not already have an active invoice for the same month/year."""
    if billing_month and invoice_type == InvoiceType.MONTHLY:
        existing = (
            Invoice.objects.filter(
                institution=institution,
                student=student,
                session=session,
                invoice_type=InvoiceType.MONTHLY,
                billing_year=billing_year,
                billing_month=billing_month,
                is_deleted=False,
            )
            .exclude(status=InvoiceStatus.CANCELLED)
            .first()
        )
        if existing:
            raise ValidationError(
                f"An active invoice ({existing.invoice_number}) already exists for student {student.student_id} in {billing_month}/{billing_year}."
            )


def _resolve_billable_items(
    student: Student,
    fee_structure: FeeStructure | None,
    billing_month: int | None,
    custom_items: list[dict[str, Any]] | None,
) -> dict[FeeHead, Decimal]:
    """Compile dictionary of FeeHead -> base amount for student."""
    items_to_bill: dict[FeeHead, Decimal] = {}

    if fee_structure:
        for item in fee_structure.items.select_related("fee_head").filter(fee_head__is_active=True):
            if (
                item.applicable_months
                and billing_month
                and billing_month not in item.applicable_months
            ):
                continue
            items_to_bill[item.fee_head] = item.amount

    assignments = StudentFeeAssignment.objects.filter(
        student=student,
        is_deleted=False,
    ).select_related("fee_head")

    for asgn in assignments:
        if asgn.is_exempt:
            items_to_bill.pop(asgn.fee_head, None)
        elif asgn.custom_amount is not None:
            items_to_bill[asgn.fee_head] = asgn.custom_amount
        elif asgn.fee_head.is_optional and asgn.fee_head not in items_to_bill:
            items_to_bill[asgn.fee_head] = asgn.custom_amount or Decimal("0.00")

    if custom_items:
        for ci in custom_items:
            items_to_bill[ci["fee_head"]] = Decimal(str(ci["amount"]))

    return items_to_bill


def generate_single_student_invoice(
    student: Student,
    session: AcademicSession,
    invoice_type: str = InvoiceType.MONTHLY,
    billing_year: int = 2026,
    billing_month: int | None = None,
    fee_structure: FeeStructure | None = None,
    custom_items: list[dict[str, Any]] | None = None,
    issue_date: date | None = None,
    due_date: date | None = None,
    title: str = "",
    as_issued: bool = True,
    fine_rule: FineRule | None = None,
) -> Invoice:
    """Generate an invoice for an individual student with itemized lines, waivers, and sequence numbering."""
    institution = student.institution
    _check_duplicate_invoice(
        institution, student, session, invoice_type, billing_year, billing_month
    )

    enrollment = (
        StudentEnrollment.objects.filter(
            institution=institution,
            student=student,
            session=session,
            status=EnrollmentStatus.ACTIVE,
            is_deleted=False,
        )
        .select_related("class_level", "section")
        .first()
    )

    if not fee_structure and enrollment and enrollment.class_level:
        fee_structure = (
            FeeStructure.objects.filter(
                institution=institution,
                session=session,
                class_level=enrollment.class_level,
                is_active=True,
                is_deleted=False,
            )
            .prefetch_related("items__fee_head")
            .first()
        )

    items_to_bill = _resolve_billable_items(student, fee_structure, billing_month, custom_items)
    if not items_to_bill:
        raise ValidationError("No applicable fee items found to invoice for this student.")

    today = timezone.localdate()
    iss_date = issue_date or today
    d_date = due_date or date(billing_year, billing_month or today.month, 15)

    month_names = [
        "",
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ]
    inv_title = title or (
        f"{month_names[billing_month]} {billing_year} Tuition & Fees"
        if billing_month
        else f"{session.name} School Fees"
    )

    with transaction.atomic():
        invoice_num = get_next_invoice_number(institution, billing_year)
        effective_fine_rule = fine_rule
        if (
            effective_fine_rule is None
            and fee_structure
            and fee_structure.late_fee_amount > Decimal("0.00")
        ):
            effective_fine_rule, _ = FineRule.objects.get_or_create(
                institution=institution,
                name=f"{fee_structure.name} Late Penalty",
                defaults={
                    "fine_type": FineType.FIXED,
                    "grace_period_days": fee_structure.grace_period_days,
                    "amount": fee_structure.late_fee_amount,
                    "is_active": True,
                },
            )
            if (
                effective_fine_rule.amount != fee_structure.late_fee_amount
                or effective_fine_rule.grace_period_days != fee_structure.grace_period_days
            ):
                effective_fine_rule.amount = fee_structure.late_fee_amount
                effective_fine_rule.grace_period_days = fee_structure.grace_period_days
                effective_fine_rule.save(
                    update_fields=["amount", "grace_period_days", "updated_at"]
                )

        inv = Invoice.objects.create(
            institution=institution,
            invoice_number=invoice_num,
            student=student,
            enrollment=enrollment,
            session=session,
            invoice_type=invoice_type,
            title=inv_title,
            billing_month=billing_month,
            billing_year=billing_year,
            status=InvoiceStatus.ISSUED if as_issued else InvoiceStatus.DRAFT,
            issue_date=iss_date,
            due_date=d_date,
            fine_rule=effective_fine_rule,
        )

        subtotal = Decimal("0.00")
        total_waiver = Decimal("0.00")
        lines = []

        for f_head, base_amt in items_to_bill.items():
            waiver_amt = calculate_applicable_waiver(
                student=student,
                fee_head=f_head,
                amount=base_amt,
                billing_date=iss_date,
            )
            payable_amt = max(Decimal("0.00"), base_amt - waiver_amt)
            subtotal += base_amt
            total_waiver += waiver_amt

            lines.append(
                InvoiceLine(
                    institution=institution,
                    invoice=inv,
                    fee_head=f_head,
                    description=f"{f_head.name_en} ({f_head.name_bn})",
                    amount=base_amt,
                    waiver_amount=waiver_amt,
                    payable_amount=payable_amt,
                )
            )

        arrears_principal = Decimal("0.00")
        arrears_fine = Decimal("0.00")
        rolled_labels: list[str] = []

        if invoice_type == InvoiceType.MONTHLY and billing_month:
            prior_unpaid = list(
                Invoice.objects.select_for_update()
                .filter(
                    institution=institution,
                    student=student,
                    session=session,
                    invoice_type=InvoiceType.MONTHLY,
                    status__in=[
                        InvoiceStatus.ISSUED,
                        InvoiceStatus.PARTIALLY_PAID,
                        InvoiceStatus.OVERDUE,
                    ],
                    due_amount__gt=Decimal("0.00"),
                    is_deleted=False,
                )
                .filter(
                    Q(billing_year__lt=billing_year)
                    | Q(billing_year=billing_year, billing_month__lt=billing_month)
                )
                .exclude(id=inv.id)
                .order_by("billing_year", "billing_month")
            )

            for prev_inv in prior_unpaid:
                prev_inv = apply_invoice_fine(prev_inv, evaluation_date=iss_date, rule=fine_rule)
                prev_fine = prev_inv.fine_amount or Decimal("0.00")
                prev_principal = max(Decimal("0.00"), prev_inv.due_amount - prev_fine)
                arrears_principal += prev_principal
                arrears_fine += prev_fine
                month_label = (
                    f"{calendar.month_name[prev_inv.billing_month]} {prev_inv.billing_year}"
                    if prev_inv.billing_month and 1 <= prev_inv.billing_month <= 12
                    else f"M{prev_inv.billing_month}/{prev_inv.billing_year}"
                )
                rolled_labels.append(f"{prev_inv.invoice_number} ({month_label})")
                prev_inv.status = InvoiceStatus.CANCELLED
                prev_inv.cancellation_reason = f"Carried forward to {inv.invoice_number}"
                prev_inv.save(update_fields=["status", "cancellation_reason", "updated_at"])

        if arrears_principal > Decimal("0.00"):
            arrears_head, _ = FeeHead.objects.get_or_create(
                institution=institution,
                code="ARREARS",
                defaults={
                    "name_en": "Previous Month Due",
                    "name_bn": "পূর্ববর্তী মাসের বকেয়া",
                    "fee_type": FeeType.OTHER,
                    "recurrence": RecurrenceType.ONE_TIME,
                    "is_optional": False,
                    "is_refundable": False,
                    "is_active": True,
                },
            )
            subtotal += arrears_principal
            lines.append(
                InvoiceLine(
                    institution=institution,
                    invoice=inv,
                    fee_head=arrears_head,
                    description=f"Previous Month Due ({', '.join(rolled_labels)})"[:255],
                    amount=arrears_principal,
                    waiver_amount=Decimal("0.00"),
                    payable_amount=arrears_principal,
                )
            )

        InvoiceLine.objects.bulk_create(lines)
        inv.subtotal_amount = subtotal
        inv.waiver_amount = total_waiver
        inv.fine_amount = arrears_fine
        inv.total_payable = max(Decimal("0.00"), subtotal - total_waiver + arrears_fine)
        inv.due_amount = inv.total_payable
        inv.save(
            update_fields=[
                "subtotal_amount",
                "waiver_amount",
                "fine_amount",
                "total_payable",
                "paid_amount",
                "due_amount",
                "updated_at",
            ]
        )
        return inv


def preview_bulk_invoices(
    institution: Institution,
    session: AcademicSession,
    class_level: ClassLevel,
    section_id: UUID | str | None = None,
    billing_month: int | None = None,
    billing_year: int = 2026,
    invoice_type: str = InvoiceType.MONTHLY,
) -> dict[str, Any]:
    """Preview summary of bulk invoice generation for a class or section."""
    enrollments_qs = StudentEnrollment.objects.filter(
        institution=institution,
        session=session,
        class_level=class_level,
        status=EnrollmentStatus.ACTIVE,
        is_deleted=False,
    ).select_related("student", "section")

    if section_id:
        enrollments_qs = enrollments_qs.filter(section_id=section_id)

    total_students = enrollments_qs.count()

    # Check for existing invoices to deduplicate
    existing_invoiced_student_ids = set(
        Invoice.objects.filter(
            institution=institution,
            session=session,
            invoice_type=invoice_type,
            billing_year=billing_year,
            billing_month=billing_month,
            is_deleted=False,
        )
        .exclude(status=InvoiceStatus.CANCELLED)
        .values_list("student_id", flat=True)
    )

    new_candidate_count = 0
    skipped_count = 0

    for enr in enrollments_qs:
        if enr.student_id in existing_invoiced_student_ids:
            skipped_count += 1
        else:
            new_candidate_count += 1

    fee_structure = (
        FeeStructure.objects.filter(
            institution=institution,
            session=session,
            class_level=class_level,
            is_active=True,
            is_deleted=False,
        )
        .prefetch_related("items__fee_head")
        .first()
    )

    estimated_total = Decimal("0.00")
    if fee_structure:
        unit_subtotal = Decimal("0.00")
        for it in fee_structure.items.all():
            if it.applicable_months and billing_month and billing_month not in it.applicable_months:
                continue
            unit_subtotal += it.amount
        estimated_total = unit_subtotal * Decimal(new_candidate_count)

    return {
        "class_level_id": str(class_level.id),
        "class_level_name": class_level.name,
        "section_id": str(section_id) if section_id else None,
        "billing_month": billing_month,
        "billing_year": billing_year,
        "total_active_students": total_students,
        "already_invoiced_count": skipped_count,
        "new_invoices_to_create": new_candidate_count,
        "has_fee_structure": bool(fee_structure),
        "estimated_total_bdt": estimated_total,
    }


def generate_bulk_invoices(
    institution: Institution,
    session: AcademicSession,
    class_level: ClassLevel,
    section_id: UUID | str | None = None,
    billing_month: int | None = None,
    billing_year: int = 2026,
    invoice_type: str = InvoiceType.MONTHLY,
    issue_date: date | None = None,
    due_date: date | None = None,
    as_issued: bool = True,
    fine_rule: FineRule | None = None,
) -> dict[str, Any]:
    """Execute bulk invoice generation for an entire class level or section."""
    enrollments_qs = StudentEnrollment.objects.filter(
        institution=institution,
        session=session,
        class_level=class_level,
        status=EnrollmentStatus.ACTIVE,
        is_deleted=False,
    ).select_related("student", "section")

    if section_id:
        enrollments_qs = enrollments_qs.filter(section_id=section_id)

    fee_structure = (
        FeeStructure.objects.filter(
            institution=institution,
            session=session,
            class_level=class_level,
            is_active=True,
            is_deleted=False,
        )
        .prefetch_related("items__fee_head")
        .first()
    )
    if not fee_structure:
        raise ValidationError(
            f"No active fee structure found for {class_level.name} ({session.name})."
        )

    # Existing invoices to skip
    existing_invoiced_student_ids = set(
        Invoice.objects.filter(
            institution=institution,
            session=session,
            invoice_type=invoice_type,
            billing_year=billing_year,
            billing_month=billing_month,
            is_deleted=False,
        )
        .exclude(status=InvoiceStatus.CANCELLED)
        .values_list("student_id", flat=True)
    )

    created_invoices = []
    skipped_count = 0

    for enr in enrollments_qs:
        if enr.student_id in existing_invoiced_student_ids:
            skipped_count += 1
            continue

        try:
            inv = generate_single_student_invoice(
                student=enr.student,
                session=session,
                invoice_type=invoice_type,
                billing_year=billing_year,
                billing_month=billing_month,
                fee_structure=fee_structure,
                issue_date=issue_date,
                due_date=due_date,
                as_issued=as_issued,
                fine_rule=fine_rule,
            )
            created_invoices.append(inv)
        except Exception:
            # Skip students with generation errors (e.g. no billable items)
            continue

    total_billed = sum((inv.total_payable for inv in created_invoices), Decimal("0.00"))

    return {
        "class_level_id": str(class_level.id),
        "total_active_students": enrollments_qs.count(),
        "created_count": len(created_invoices),
        "skipped_duplicate_count": skipped_count,
        "total_billed_bdt": total_billed,
        "created_invoice_ids": [str(inv.id) for inv in created_invoices],
    }


def issue_invoice(invoice: Invoice) -> Invoice:
    """Transition draft invoice to issued status."""
    if invoice.status != InvoiceStatus.DRAFT:
        raise ValidationError(
            f"Only draft invoices can be issued. Current status: {invoice.status}"
        )
    invoice.status = InvoiceStatus.ISSUED
    invoice.save(update_fields=["status", "updated_at"])
    return invoice


def cancel_invoice(invoice: Invoice, reason: str = "") -> Invoice:
    """Cancel an invoice with mandatory audit reason."""
    if invoice.status == InvoiceStatus.PAID:
        raise ValidationError(
            "Fully paid invoices cannot be cancelled. Use refund workflow instead."
        )
    invoice.status = InvoiceStatus.CANCELLED
    invoice.cancellation_reason = reason
    invoice.save(update_fields=["status", "cancellation_reason", "updated_at"])
    return invoice


def sync_overdue_and_arrears(
    institution: Institution,
    billing_year: int | None = None,
    billing_month: int | None = None,
) -> dict[str, int]:
    """Evaluate overdue penalties and roll older unpaid monthly invoices into current-month ones."""
    today = timezone.localdate()
    target_year = billing_year or today.year
    target_month = billing_month or today.month

    # 1. Evaluate overdue penalties on all unpaid/overdue invoices past due_date
    unpaid_qs = Invoice.objects.filter(
        institution=institution,
        status__in=[InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.OVERDUE],
        due_date__lt=today,
        due_amount__gt=Decimal("0.00"),
        is_deleted=False,
    ).select_related("fine_rule", "enrollment", "session")

    fines_updated = 0
    for inv in unpaid_qs:
        old_fine = inv.fine_amount
        updated = apply_invoice_fine(inv, evaluation_date=today)
        if updated.fine_amount != old_fine:
            fines_updated += 1

    # 2. Roll older unpaid monthly invoices into existing current-month invoices
    current_invoices = Invoice.objects.filter(
        institution=institution,
        invoice_type=InvoiceType.MONTHLY,
        billing_year=target_year,
        billing_month=target_month,
        status__in=[InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.OVERDUE],
        is_deleted=False,
    ).select_related("student", "session")

    arrears_rolled = 0
    with transaction.atomic():
        for curr_inv in current_invoices:
            prior_unpaid = list(
                Invoice.objects.select_for_update()
                .filter(
                    institution=institution,
                    student=curr_inv.student,
                    session=curr_inv.session,
                    invoice_type=InvoiceType.MONTHLY,
                    status__in=[
                        InvoiceStatus.ISSUED,
                        InvoiceStatus.PARTIALLY_PAID,
                        InvoiceStatus.OVERDUE,
                    ],
                    due_amount__gt=Decimal("0.00"),
                    is_deleted=False,
                )
                .filter(
                    Q(billing_year__lt=target_year)
                    | Q(billing_year=target_year, billing_month__lt=target_month)
                )
                .exclude(id=curr_inv.id)
                .order_by("billing_year", "billing_month")
            )
            if not prior_unpaid:
                continue

            arrears_principal = Decimal("0.00")
            arrears_fine = Decimal("0.00")
            rolled_labels: list[str] = []
            for prev_inv in prior_unpaid:
                prev_fine = prev_inv.fine_amount or Decimal("0.00")
                prev_principal = max(Decimal("0.00"), prev_inv.due_amount - prev_fine)
                arrears_principal += prev_principal
                arrears_fine += prev_fine
                month_label = (
                    f"{calendar.month_name[prev_inv.billing_month]} {prev_inv.billing_year}"
                    if prev_inv.billing_month and 1 <= prev_inv.billing_month <= 12
                    else f"M{prev_inv.billing_month}/{prev_inv.billing_year}"
                )
                rolled_labels.append(f"{prev_inv.invoice_number} ({month_label})")
                prev_inv.status = InvoiceStatus.CANCELLED
                prev_inv.cancellation_reason = f"Carried forward to {curr_inv.invoice_number}"
                prev_inv.save(update_fields=["status", "cancellation_reason", "updated_at"])

            if arrears_principal > Decimal("0.00"):
                arrears_head, _ = FeeHead.objects.get_or_create(
                    institution=institution,
                    code="ARREARS",
                    defaults={
                        "name_en": "Previous Month Due",
                        "name_bn": "পূর্ববর্তী মাসের বকেয়া",
                        "fee_type": FeeType.OTHER,
                        "recurrence": RecurrenceType.ONE_TIME,
                        "is_optional": False,
                        "is_refundable": False,
                        "is_active": True,
                    },
                )
                existing_line = InvoiceLine.objects.filter(
                    invoice=curr_inv, fee_head=arrears_head
                ).first()
                if existing_line:
                    existing_line.amount += arrears_principal
                    existing_line.payable_amount += arrears_principal
                    existing_line.save(update_fields=["amount", "payable_amount", "updated_at"])
                else:
                    InvoiceLine.objects.create(
                        institution=institution,
                        invoice=curr_inv,
                        fee_head=arrears_head,
                        description=f"Previous Month Due ({', '.join(rolled_labels)})"[:255],
                        amount=arrears_principal,
                        waiver_amount=Decimal("0.00"),
                        payable_amount=arrears_principal,
                    )
                curr_inv.subtotal_amount += arrears_principal

            curr_inv.fine_amount += arrears_fine
            curr_inv.total_payable = max(
                Decimal("0.00"),
                curr_inv.subtotal_amount - curr_inv.waiver_amount + curr_inv.fine_amount,
            )
            curr_inv.due_amount = max(
                Decimal("0.00"), curr_inv.total_payable - curr_inv.paid_amount
            )
            curr_inv.save(
                update_fields=[
                    "subtotal_amount",
                    "fine_amount",
                    "total_payable",
                    "due_amount",
                    "updated_at",
                ]
            )
            arrears_rolled += len(prior_unpaid)

        # 3. Ensure approved StudentWaivers are reflected on unpaid current-month invoices
        for curr_inv in current_invoices:
            if apply_student_waivers_to_invoice(curr_inv):
                fines_updated += 0  # kept for return shape compatibility

    return {"fines_updated": fines_updated, "arrears_rolled": arrears_rolled}


def apply_student_waivers_to_invoice(invoice: Invoice) -> bool:
    """Re-evaluate approved StudentWaivers on an unpaid invoice's non-arrears lines."""
    if invoice.status not in [
        InvoiceStatus.ISSUED,
        InvoiceStatus.PARTIALLY_PAID,
        InvoiceStatus.OVERDUE,
    ]:
        return False

    ref_date = invoice.issue_date or timezone.localdate()
    total_waiver = Decimal("0.00")
    changed = False

    for line in invoice.lines.select_related("fee_head").all():
        if line.fee_head.code == "ARREARS":
            total_waiver += line.waiver_amount
            continue
        new_waiver = calculate_applicable_waiver(
            invoice.student, line.fee_head, line.amount, billing_date=ref_date
        )
        if new_waiver != line.waiver_amount:
            line.waiver_amount = new_waiver
            line.payable_amount = max(Decimal("0.00"), line.amount - new_waiver)
            line.save(update_fields=["waiver_amount", "payable_amount", "updated_at"])
            changed = True
        total_waiver += line.waiver_amount

    if changed or total_waiver != invoice.waiver_amount:
        invoice.waiver_amount = total_waiver
        invoice.total_payable = max(
            Decimal("0.00"),
            invoice.subtotal_amount - invoice.waiver_amount + invoice.fine_amount,
        )
        invoice.due_amount = max(Decimal("0.00"), invoice.total_payable - invoice.paid_amount)
        invoice.save(update_fields=["waiver_amount", "total_payable", "due_amount", "updated_at"])
        return True
    return False


def ensure_monthly_invoices_for_period(
    institution: Institution,
    billing_year: int | None = None,
    billing_month: int | None = None,
    class_level_id: UUID | str | None = None,
    section_id: UUID | str | None = None,
) -> dict[str, int]:
    """Idempotently ensure monthly invoices exist for active students and evaluate overdue fines."""
    from apps.institutions.selectors import get_current_academic_session

    today = timezone.localdate()
    target_year = billing_year or today.year
    target_month = billing_month or today.month

    session = get_current_academic_session(institution.id)
    if not session:
        return {"created": 0, "fines_updated": 0}

    enrollments_qs = StudentEnrollment.objects.filter(
        institution=institution,
        session=session,
        status=EnrollmentStatus.ACTIVE,
        is_deleted=False,
    ).select_related("student", "class_level")
    if class_level_id:
        enrollments_qs = enrollments_qs.filter(class_level_id=class_level_id)
    if section_id:
        enrollments_qs = enrollments_qs.filter(section_id=section_id)

    active_structures = {
        fs.class_level_id: fs
        for fs in FeeStructure.objects.filter(
            institution=institution,
            session=session,
            is_active=True,
            is_deleted=False,
        ).prefetch_related("items__fee_head")
    }

    existing_student_ids = set(
        Invoice.objects.filter(
            institution=institution,
            session=session,
            invoice_type=InvoiceType.MONTHLY,
            billing_year=target_year,
            billing_month=target_month,
            is_deleted=False,
        )
        .exclude(status=InvoiceStatus.CANCELLED)
        .values_list("student_id", flat=True)
    )

    created_count = 0
    for enr in enrollments_qs:
        if enr.student_id in existing_student_ids:
            continue
        fs = active_structures.get(enr.class_level_id)
        if not fs:
            continue
        try:
            generate_single_student_invoice(
                student=enr.student,
                session=session,
                invoice_type=InvoiceType.MONTHLY,
                billing_year=target_year,
                billing_month=target_month,
                fee_structure=fs,
                as_issued=True,
            )
            created_count += 1
        except Exception:
            continue

    sync_res = sync_overdue_and_arrears(
        institution=institution,
        billing_year=target_year,
        billing_month=target_month,
    )
    return {"created": created_count, "fines_updated": sync_res["fines_updated"]}
