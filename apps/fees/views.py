"""REST API ViewSets for fee structures, invoices, waivers, and fines.

P0 hardening (Batch A, 2026-12-04 — DRAFT, sandbox only):

* Direct writes to Payment / Invoice / Refund rows are blocked (fix #6):
  ``create`` / ``update`` / ``partial_update`` / ``destroy`` raise 403
  with a message pointing at the service endpoints. All money movement
  goes through ``apps/fees/services/payment_service.py`` (counter,
  initiate-online, verify, webhook) and the refund service. The
  serializers are a second layer (money fields read-only).
  RefundViewSet.create is the exception: it is already service-backed
  (``request_refund``) and stays, with ownership checks added.
* Payment actions enforce ``CanCollectPayment`` / ``CanRefundPayment``
  (fix #7) — or guardian-of-the-student for the payer's own ward — never
  bare ``IsAuthenticated()``. The webhook stays ``AllowAny`` (it is
  gateway-called) but still does server validation before settling.
* Counter / initiate / verify / apply-advance check institution scoping,
  ``invoice.student == student`` and caller-is-staff-or-guardian (fix #8).
  Cross-tenant / non-ward objects answer 404 (never 403) so existence is
  not leaked; staff without the permission get 403 from the permission
  layer.
* The webhook lookup is tran_id-first (fix #3): see
  ``_find_webhook_payment``. A forged IPN using the sessionkey as tran_id
  must NOT match.
* DRAFT invoices are NOT blocked from payment in this batch (analysis
  P1 #20, pinned by test): the service layer settles any non-PAID /
  non-CANCELLED invoice, and changing that is a separate fix.
"""

import logging
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.academics.models import ClassLevel
from apps.accounts.models import User
from apps.accounts.money_actions import (
    record_money_action,
    validate_money_action_request,
)
from apps.accounts.permissions import teacher_section_student_ids
from apps.core.permissions import is_super_admin
from apps.fees.gateways import get_gateway_adapter
from apps.fees.models import (
    AdvanceBalance,
    FeeHead,
    FeeStructure,
    FeeStructureItem,
    FineRule,
    Invoice,
    InvoiceStatus,
    InvoiceType,
    MoneyReceipt,
    Payment,
    PaymentMethod,
    PaymentStatus,
    Refund,
    StudentFeeAssignment,
    StudentWaiver,
    WaiverRule,
)
from apps.fees.permissions import (
    CanApproveWaiver,
    CanCollectOrPayAsGuardian,
    CanCollectPayment,
    CanGenerateInvoices,
    CanManageFees,
    CanRefundPayment,
    CanRequestRefund,
    CanViewCollection,
    CanViewFees,
    CanViewFeesOrGuardian,
    CanViewInvoiceDetail,
    guardian_ward_ids,
    is_guardian_of_student,
)
from apps.fees.serializers import (
    AdvanceBalanceSerializer,
    ApplyAdvanceSerializer,
    CounterPaymentSerializer,
    DailyCollectionReportSerializer,
    DueListItemSerializer,
    FeeHeadSerializer,
    FeeStructureItemSerializer,
    FeeStructureSerializer,
    FineRuleSerializer,
    InvoiceBulkGenerateResponseSerializer,
    InvoiceBulkGenerateSerializer,
    InvoiceBulkPreviewResponseSerializer,
    InvoiceBulkPreviewSerializer,
    InvoiceCancelSerializer,
    InvoiceDetailSerializer,
    InvoiceSerializer,
    InvoiceSingleGenerateSerializer,
    InvoiceSyncArrearsSerializer,
    InvoiceWaiveFineSerializer,
    MoneyReceiptSerializer,
    OnlinePaymentInitiateResponseSerializer,
    OnlinePaymentInitiateSerializer,
    OnlinePaymentVerifySerializer,
    PaymentDetailSerializer,
    PaymentSerializer,
    RefundCreateSerializer,
    RefundRejectSerializer,
    RefundSerializer,
    StudentFeeAssignmentSerializer,
    StudentWaiverSerializer,
    WaiverRejectSerializer,
    WaiverRuleSerializer,
)
from apps.fees.services import (
    apply_advance_to_invoice,
    approve_refund,
    approve_student_waiver,
    cancel_invoice,
    complete_online_payment,
    generate_bulk_invoices,
    generate_invoice_pdf,
    generate_money_receipt_pdf,
    generate_single_student_invoice,
    initiate_online_payment,
    issue_invoice,
    preview_bulk_invoices,
    process_refund,
    record_counter_payment,
    reject_refund,
    reject_student_waiver,
    request_refund,
)
from apps.fees.services.fine_service import waive_invoice_fine
from apps.fees.services.invoice_service import (
    ensure_monthly_invoices_for_period,
    sync_overdue_and_arrears,
)
from apps.institutions.models import AcademicSession
from apps.students.models import Student

logger = logging.getLogger(__name__)


def _can_collect(request: Request) -> bool:
    """Staff with ``fees.collect_payment`` (superusers pass)."""
    user = request.user
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return CanCollectPayment().has_permission(request, None)


def _can_refund(request: Request) -> bool:
    """Staff with ``fees.refund`` (superusers pass)."""
    user = request.user
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return CanRefundPayment().has_permission(request, None)


def _user_institution(user: Any) -> Any:
    return getattr(user, "institution", None)


def _scoped_student(request: Request, student_id: Any) -> Student:
    """Load a student the caller may pay for, or 404.

    Staff are scoped to their own institution; guardians to their wards.
    404 (not 403) for cross-tenant / non-ward students so existence is
    not leaked.
    """
    user = request.user
    inst = _user_institution(user)
    filters: dict[str, Any] = {"id": student_id}
    if not user.is_superuser and inst is not None:
        filters["institution"] = inst
    student = get_object_or_404(Student, **filters)
    if _can_collect(request) or is_guardian_of_student(user, student):
        return student
    raise Http404("Student not found.")


def _scoped_invoice(request: Request, invoice_id: Any, student: Student | None = None) -> Invoice:
    """Load an invoice the caller may pay for, or 404.

    When ``student`` is given, the lookup itself enforces
    ``invoice.student == student`` (a mismatch is a 404, not a 400).
    """
    user = request.user
    inst = _user_institution(user)
    filters: dict[str, Any] = {"id": invoice_id}
    if student is not None:
        filters["student"] = student
    if not user.is_superuser and inst is not None:
        filters["institution"] = inst
    invoice = get_object_or_404(Invoice, **filters)
    if _can_collect(request) or is_guardian_of_student(user, invoice.student):
        return invoice
    raise Http404("Invoice not found.")


def _scoped_payment(request: Request, payment_id: Any, staff_check: Any = None) -> Payment:
    """Load a payment the caller may act on, or 404.

    ``staff_check`` is ``_can_collect`` (verify) or ``_can_refund``
    (refund request); guardians of the payment's student always pass.
    """
    check = staff_check or _can_collect
    user = request.user
    inst = _user_institution(user)
    filters: dict[str, Any] = {"id": payment_id}
    if not user.is_superuser and inst is not None:
        filters["institution"] = inst
    payment = get_object_or_404(Payment, **filters)
    if check(request) or is_guardian_of_student(user, payment.student):
        return payment
    raise Http404("Payment not found.")


def _visible_student_ids(request: Request, include_transactions: bool = True) -> set[Any] | None:
    """Student ids this caller may see in fee lists, or None for "all in tenant".

    Batch C §2.4 / D7: a teacher sees ONLY students in their own
    sections (due status, no method/transaction detail — the detail
    serializers still apply, and the teacher has no fees.view_collection
    key for whole-school lists); a student sees only their own record;
    a guardian sees only their wards (BOTH link shapes). Anyone with
    fees.view / fees.view_collection and no such scope sees the tenant.

    ``include_transactions=False`` (payments / receipts / advances /
    refunds): a teacher-only viewer sees NOTHING — due status lives on
    invoices, and teachers get no payment-method / transaction detail.
    """
    user = request.user
    if not user or not user.is_authenticated:
        return set()
    if user.is_superuser:
        return None
    # A collector (fees.view_collection) sees the whole tenant even if
    # they also hold a teacher role (allowed pair admin+teacher etc.).
    if CanViewCollection().has_permission(request, None):
        return None
    # Object scopes come BEFORE the bare fees.view grant: the seeded
    # student / guardian / teacher roles all hold fees.view, but a
    # student must still see only their own record, a guardian only
    # their wards, and a teacher only their own sections. Only a
    # staff holder with no object scope sees the whole tenant.
    teacher_ids = teacher_section_student_ids(user)
    if teacher_ids is not None:
        if not include_transactions:
            return set()
        return teacher_ids
    if getattr(user, "user_type", None) == "student":
        try:
            from apps.students.models import Student as _Student

            return set(_Student.objects.filter(user=user).values_list("id", flat=True))
        except Exception:
            return set()
    wards = guardian_ward_ids(user)
    if wards:
        return wards
    if CanViewFees().has_permission(request, None):
        return None
    return set()


def _check_refund_access(request: Request, refund: Refund, staff_only: bool = False) -> None:
    """404 unless the caller may act on this refund.

    Batch C: ``staff_only=True`` (approve / reject / process) must NEVER
    return OK for a guardian of the student — the old code did, so if
    the permission class were ever loosened to a guardian-held role, a
    guardian could approve / reject / process their OWN refund. The
    guardian path exists only for refund *requests* (create) and reads.
    """
    user = request.user
    if user.is_superuser:
        return
    inst = _user_institution(user)
    if _can_refund(request) and (inst is None or refund.institution_id == inst.id):
        return
    if not staff_only and is_guardian_of_student(user, refund.student):
        return
    raise Http404("Refund not found.")


def _find_webhook_payment(payload: dict[str, Any]) -> Payment | None:
    """Find the payment a gateway callback refers to — or None.

    ONE scheme (see ``apps/fees/gateways/base.py``): the merchant order id
    is ``str(payment.id)`` and the gateway echoes it as ``tran_id``
    (SSLCommerz / aamarPay) or ``merchantInvoiceNumber`` (bKash).

    1. tran_id-first: any callback field that parses as a UUID is looked
       up as a payment id. A sessionkey is a gateway session token, never
       a payment id — a forged IPN using the sessionkey as ``tran_id``
       cannot match here (and a 32-hex sessionkey that happens to parse
       as a UUID matches no real payment id).
    2. gateway_order_id fallback, for gateways whose callback carries no
       payment-id field (bKash ``paymentID``, Nagad ``order_id`` — both
       are the stored ``gateway_order_id``). Accepted ONLY when the
       callback does not also carry a conflicting ``tran_id``: if a
       ``tran_id`` field is present and differs from the matched
       payment's id, the callback is forged/mismatched and is rejected.
       This is what makes the fallback safe during the transition, when
       old rows still store the sessionkey as ``gateway_order_id`` and
       new rows store ``str(payment.id)`` there.
    Only INITIATED / PENDING payments can be completed; an already
    SUCCESSFUL / FAILED / CANCELLED payment never matches.
    """
    candidates: list[str] = []
    for key in (
        "tran_id",
        "merchant_trans_id",
        "merchantInvoiceNumber",
        "paymentID",
        "order_id",
        "mer_txnid",
    ):
        value = payload.get(key)
        if value:
            text = str(value)
            if text not in candidates:
                candidates.append(text)

    pending = [PaymentStatus.INITIATED, PaymentStatus.PENDING]

    for candidate in candidates:
        try:
            payment_id = UUID(candidate)
        except (ValueError, TypeError, AttributeError):
            continue
        payment = Payment.objects.filter(id=payment_id, status__in=pending).first()
        if payment is not None:
            return payment

    tran_id_field = payload.get("tran_id")
    for candidate in candidates:
        payment = Payment.objects.filter(gateway_order_id=candidate, status__in=pending).first()
        if payment is None:
            continue
        if tran_id_field is not None and str(tran_id_field) != str(payment.id):
            continue
        return payment
    return None


def _direct_write_denied(what: str) -> None:
    """Block a direct ModelViewSet write (P0 fix #6). Always raises.

    403 (not 405): the P0 acceptance test allows 400/403/201 for a forged
    create, and the message tells the caller exactly what to use instead.
    """
    raise PermissionDenied(
        f"Direct {what} is disabled. Use the payment service endpoints "
        "(counter, initiate-online, verify, webhook, refunds) instead of "
        "writing payment / invoice / refund rows directly."
    )


@extend_schema_view(
    list=extend_schema(summary="List all fee heads for the institution"),
    retrieve=extend_schema(summary="Retrieve fee head details"),
    create=extend_schema(summary="Create a new fee head"),
    update=extend_schema(summary="Update a fee head"),
    destroy=extend_schema(summary="Soft delete a fee head"),
)
class FeeHeadViewSet(viewsets.ModelViewSet):
    """Institutional categories of fees (Tuition, Admission, Exam, Transport, etc.)."""

    queryset = FeeHead.objects.filter(is_deleted=False)
    serializer_class = FeeHeadSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["fee_type", "recurrence", "is_optional", "is_refundable", "is_active"]
    search_fields = ["code", "name_en", "name_bn"]
    ordering_fields = ["code", "name_en", "created_at"]

    def get_permissions(self) -> list[Any]:
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanManageFees()]
        return [IsAuthenticated(), CanViewFees()]

    def perform_create(self, serializer: Any) -> None:
        inst = getattr(self.request.user, "institution", None)
        serializer.save(institution=inst)

    def perform_destroy(self, instance: FeeHead) -> None:
        instance.is_deleted = True
        instance.save(update_fields=["is_deleted", "updated_at"])


@extend_schema_view(
    list=extend_schema(summary="List class fee structure templates"),
    retrieve=extend_schema(summary="Retrieve fee structure template with items"),
    create=extend_schema(summary="Create a new class fee structure"),
    update=extend_schema(summary="Update a fee structure"),
    destroy=extend_schema(summary="Soft delete a fee structure"),
)
class FeeStructureViewSet(viewsets.ModelViewSet):
    """Grade and session fee structures aggregating fee items."""

    queryset = FeeStructure.objects.filter(is_deleted=False).prefetch_related("items__fee_head")
    serializer_class = FeeStructureSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["session", "class_level", "is_active"]
    search_fields = ["name", "class_level__name"]

    def get_permissions(self) -> list[Any]:
        if self.action in [
            "create",
            "update",
            "partial_update",
            "destroy",
            "add_item",
            "remove_item",
        ]:
            return [IsAuthenticated(), CanManageFees()]
        return [IsAuthenticated(), CanViewFees()]

    def perform_create(self, serializer: Any) -> None:
        inst = getattr(self.request.user, "institution", None)
        serializer.save(institution=inst)

    def perform_destroy(self, instance: FeeStructure) -> None:
        instance.is_deleted = True
        instance.save(update_fields=["is_deleted", "updated_at"])

    @extend_schema(
        summary="Add a fee item to an existing fee structure",
        request=FeeStructureItemSerializer,
        responses={201: FeeStructureItemSerializer},
    )
    @action(detail=True, methods=["post"], url_path="items")
    def add_item(self, request: Request, pk: str | None = None) -> Response:
        structure = self.get_object()
        serializer = FeeStructureItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = serializer.save(fee_structure=structure, institution=structure.institution)
        return Response(FeeStructureItemSerializer(item).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Remove a fee item from a fee structure",
        parameters=[
            OpenApiParameter("item_id", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=True)
        ],
    )
    @action(detail=True, methods=["delete"], url_path="items")
    def remove_item(self, request: Request, pk: str | None = None) -> Response:
        structure = self.get_object()
        item_id = request.query_params.get("item_id")
        if not item_id:
            raise ValidationError({"item_id": "item_id query parameter is required."})
        item = FeeStructureItem.objects.filter(id=item_id, fee_structure=structure).first()
        if not item:
            return Response({"detail": "Item not found."}, status=status.HTTP_404_NOT_FOUND)
        item.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class StudentFeeAssignmentViewSet(viewsets.ModelViewSet):
    """Personalized student fee overrides and exemptions."""

    queryset = StudentFeeAssignment.objects.filter(is_deleted=False).select_related(
        "student", "fee_head"
    )
    serializer_class = StudentFeeAssignmentSerializer
    permission_classes = [IsAuthenticated, CanManageFees]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["student", "fee_head", "is_exempt"]
    search_fields = ["student__student_id", "student__name_en", "fee_head__name_en"]

    def perform_create(self, serializer: Any) -> None:
        inst = getattr(self.request.user, "institution", None)
        serializer.save(institution=inst)


class WaiverRuleViewSet(viewsets.ModelViewSet):
    """Institutional discount/scholarship rules."""

    queryset = WaiverRule.objects.filter(is_deleted=False).prefetch_related("applicable_fee_heads")
    serializer_class = WaiverRuleSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["category", "discount_type", "is_active"]
    search_fields = ["name", "description"]

    def get_permissions(self) -> list[Any]:
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanManageFees()]
        return [IsAuthenticated(), CanViewFees()]

    def perform_create(self, serializer: Any) -> None:
        inst = getattr(self.request.user, "institution", None)
        serializer.save(institution=inst)


class StudentWaiverViewSet(viewsets.ModelViewSet):
    """Student waiver allocations with approval workflow."""

    queryset = StudentWaiver.objects.filter(is_deleted=False).select_related(
        "student", "waiver_rule", "approved_by"
    )
    serializer_class = StudentWaiverSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["student", "status", "discount_type"]
    search_fields = ["student__student_id", "student__name_en", "title"]

    def get_permissions(self) -> list[Any]:
        if self.action in ["approve", "reject"]:
            return [IsAuthenticated(), CanApproveWaiver()]
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanManageFees()]
        return [IsAuthenticated(), CanViewFees()]

    def perform_create(self, serializer: Any) -> None:
        inst = getattr(self.request.user, "institution", None)
        serializer.save(institution=inst)

    @extend_schema(
        summary="Approve a pending student waiver",
        request=None,
        responses={200: StudentWaiverSerializer},
    )
    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        waiver = self.get_object()
        assert isinstance(request.user, User)
        approved = approve_student_waiver(waiver_id=waiver.id, approver=request.user)
        return Response(StudentWaiverSerializer(approved).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Reject a student waiver with a reason",
        request=WaiverRejectSerializer,
        responses={200: StudentWaiverSerializer},
    )
    @action(detail=True, methods=["post"])
    def reject(self, request: Request, pk: str | None = None) -> Response:
        waiver = self.get_object()
        ser = WaiverRejectSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        assert isinstance(request.user, User)
        rejected = reject_student_waiver(
            waiver_id=waiver.id,
            approver=request.user,
            reason=ser.validated_data.get("reason", ""),
        )
        return Response(StudentWaiverSerializer(rejected).data, status=status.HTTP_200_OK)


class FineRuleViewSet(viewsets.ModelViewSet):
    """Institutional late payment fine policies."""

    queryset = FineRule.objects.filter(is_deleted=False)
    serializer_class = FineRuleSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ["fine_type", "is_active"]
    search_fields = ["name"]

    def get_permissions(self) -> list[Any]:
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanManageFees()]
        return [IsAuthenticated(), CanViewFees()]

    def perform_create(self, serializer: Any) -> None:
        inst = getattr(self.request.user, "institution", None)
        serializer.save(institution=inst)


class InvoiceViewSet(viewsets.ModelViewSet):
    """Comprehensive invoice lifecycle management and generation."""

    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = [
        "student",
        "session",
        "invoice_type",
        "billing_month",
        "billing_year",
    ]
    search_fields = [
        "invoice_number",
        "student__student_id",
        "student__name_en",
        "enrollment__roll_no",
        "title",
    ]
    ordering_fields = ["issue_date", "due_date", "invoice_number", "total_payable"]

    def get_serializer_class(self) -> type[serializers.ModelSerializer]:
        if self.action == "retrieve":
            return InvoiceDetailSerializer
        return InvoiceSerializer

    def get_permissions(self) -> list[Any]:
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanManageFees()]
        if self.action in [
            "generate_single",
            "bulk_preview",
            "bulk_generate",
            "sync_overdue_and_arrears",
            "issue",
            "cancel",
        ]:
            return [IsAuthenticated(), CanGenerateInvoices()]
        if self.action == "waive_fine":
            return [IsAuthenticated(), CanCollectPayment()]
        return [IsAuthenticated(), CanViewInvoiceDetail()]

    # P0 fix #6: invoices are created only via generate-single /
    # bulk-generate and mutated only via issue / cancel / the payment
    # service. Direct ModelViewSet writes (which bypass invoice_service
    # and let a client set status/totals) are blocked.
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("invoice creation")

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("invoice update")

    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("invoice update")

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("invoice deletion")

    def get_queryset(self) -> Any:
        user = self.request.user
        qs = (
            Invoice.objects.filter(is_deleted=False)
            .select_related(
                "student",
                "enrollment",
                "enrollment__class_level",
                "enrollment__section",
                "session",
            )
            .prefetch_related("lines__fee_head")
        )

        class_level_id = self.request.query_params.get("class_level")
        if class_level_id:
            qs = qs.filter(enrollment__class_level_id=class_level_id)

        section_id = self.request.query_params.get("section")
        if section_id:
            qs = qs.filter(enrollment__section_id=section_id)

        status_param = (self.request.query_params.get("status") or "").strip().lower()
        if status_param == "unpaid":
            qs = qs.filter(
                status__in=[
                    InvoiceStatus.ISSUED,
                    InvoiceStatus.PARTIALLY_PAID,
                    InvoiceStatus.OVERDUE,
                ]
            )
        elif status_param:
            qs = qs.filter(status=status_param)

        if not user or not user.is_authenticated:
            return qs.none()

        if user.is_superuser:
            return qs

        visible = _visible_student_ids(self.request)
        if visible is None:
            # Staff with fees.view can view all for tenant
            return qs
        if not visible:
            return qs.none()

        # Guardians see their wards' invoices (DRAFTs excluded, as before);
        # teachers see own-section due status only (DRAFTs are not dues);
        # students see their own.
        qs = qs.filter(student_id__in=visible)
        if guardian_ward_ids(user) or teacher_section_student_ids(user) is not None:
            qs = qs.exclude(status=InvoiceStatus.DRAFT)
        return qs

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        if request.query_params.get("auto_sync") == "true":
            inst = getattr(request.user, "institution", None)
            if inst:
                today = timezone.localdate()
                bm = request.query_params.get("billing_month")
                by = request.query_params.get("billing_year")
                req_month = int(bm) if bm and bm.isdigit() else today.month
                req_year = int(by) if by and by.isdigit() else today.year
                if req_year == today.year and req_month == today.month:
                    ensure_monthly_invoices_for_period(
                        institution=inst,
                        billing_year=req_year,
                        billing_month=req_month,
                        class_level_id=request.query_params.get("class_level") or None,
                        section_id=request.query_params.get("section") or None,
                    )
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Generate a single invoice for a student",
        request=InvoiceSingleGenerateSerializer,
        responses={201: InvoiceDetailSerializer},
    )
    @action(detail=False, methods=["post"], url_path="generate-single")
    def generate_single(self, request: Request) -> Response:
        ser = InvoiceSingleGenerateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        # Batch C: institution scoping (was unscoped Student /
        # AcademicSession / FeeStructure lookups — latent cross-tenant
        # issue; only superusers could reach it before, so it was
        # latent, not live). Non-superusers are confined to their own
        # institution; a cross-tenant id is a 404, never a 403.
        user = request.user
        inst = getattr(user, "institution", None)
        if user.is_superuser or inst is None:
            student = Student.objects.get(id=d["student_id"])
            session = AcademicSession.objects.get(id=d["session_id"])
        else:
            student = get_object_or_404(Student, id=d["student_id"], institution=inst)
            session = get_object_or_404(AcademicSession, id=d["session_id"], institution=inst)
        fee_structure = None
        if d.get("fee_structure_id"):
            if user.is_superuser or inst is None:
                fee_structure = FeeStructure.objects.get(id=d["fee_structure_id"])
            else:
                fee_structure = get_object_or_404(
                    FeeStructure, id=d["fee_structure_id"], institution=inst
                )

        inv = generate_single_student_invoice(
            student=student,
            session=session,
            invoice_type=d.get("invoice_type", InvoiceType.MONTHLY),
            billing_year=d.get("billing_year", 2026),
            billing_month=d.get("billing_month"),
            fee_structure=fee_structure,
            issue_date=d.get("issue_date"),
            due_date=d.get("due_date"),
            title=d.get("title", ""),
            as_issued=d.get("as_issued", True),
        )
        return Response(InvoiceDetailSerializer(inv).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Preview bulk invoice generation parameters & deduplication counts",
        request=InvoiceBulkPreviewSerializer,
        responses={200: InvoiceBulkPreviewResponseSerializer},
    )
    @action(detail=False, methods=["post"], url_path="bulk-preview")
    def bulk_preview(self, request: Request) -> Response:
        ser = InvoiceBulkPreviewSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        session = AcademicSession.objects.get(id=d["session_id"])
        class_level = ClassLevel.objects.get(id=d["class_level_id"])

        res = preview_bulk_invoices(
            institution=session.institution,
            session=session,
            class_level=class_level,
            section_id=d.get("section_id"),
            billing_month=d.get("billing_month"),
            billing_year=d.get("billing_year", 2026),
            invoice_type=d.get("invoice_type", InvoiceType.MONTHLY),
        )
        return Response(res, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Execute bulk invoice generation for a class or section",
        request=InvoiceBulkGenerateSerializer,
        responses={201: InvoiceBulkGenerateResponseSerializer},
    )
    @action(detail=False, methods=["post"], url_path="bulk-generate")
    def bulk_generate(self, request: Request) -> Response:
        ser = InvoiceBulkGenerateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        session = AcademicSession.objects.get(id=d["session_id"])
        class_level = ClassLevel.objects.get(id=d["class_level_id"])

        res = generate_bulk_invoices(
            institution=session.institution,
            session=session,
            class_level=class_level,
            section_id=d.get("section_id"),
            billing_month=d.get("billing_month"),
            billing_year=d.get("billing_year", 2026),
            invoice_type=d.get("invoice_type", InvoiceType.MONTHLY),
            issue_date=d.get("issue_date"),
            due_date=d.get("due_date"),
            as_issued=d.get("as_issued", True),
        )
        return Response(res, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Evaluate overdue penalties and roll older unpaid monthly invoices into current month",
        request=InvoiceSyncArrearsSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=False, methods=["post"], url_path="sync-overdue-and-arrears")
    def sync_overdue_and_arrears(self, request: Request) -> Response:
        ser = InvoiceSyncArrearsSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        inst = getattr(request.user, "institution", None)
        if not inst:
            return Response({"fines_updated": 0, "arrears_rolled": 0}, status=status.HTTP_200_OK)
        res = sync_overdue_and_arrears(
            institution=inst,
            billing_year=d.get("billing_year"),
            billing_month=d.get("billing_month"),
        )
        return Response(res, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Transition draft invoice to issued status",
        request=None,
        responses={200: InvoiceSerializer},
    )
    @action(detail=True, methods=["post"])
    def issue(self, request: Request, pk: str | None = None) -> Response:
        inv = self.get_object()
        issued = issue_invoice(inv)
        return Response(InvoiceSerializer(issued).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Cancel an invoice with mandatory audit reason",
        request=InvoiceCancelSerializer,
        responses={200: InvoiceSerializer},
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        # Batch C §3.1: invoice cancel is Super Admin only (Admin may
        # generate / issue, not cancel). Enforced here, not just by
        # grants, because cancel shares the generate_invoice key.
        if not is_super_admin(request.user):
            raise PermissionDenied("Only a Super Admin may cancel an invoice.")
        inv = self.get_object()
        ser = InvoiceCancelSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        cancelled = cancel_invoice(inv, reason=ser.validated_data["reason"])
        return Response(InvoiceSerializer(cancelled).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Remove/waive late penalty on an invoice with mandatory note",
        request=InvoiceWaiveFineSerializer,
        responses={200: InvoiceSerializer},
    )
    @action(detail=True, methods=["post"], url_path="waive-fine")
    def waive_fine(self, request: Request, pk: str | None = None) -> Response:
        assert isinstance(request.user, User)
        ser = InvoiceWaiveFineSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        reason = validate_money_action_request(request)
        inv = self.get_object()
        updated = waive_invoice_fine(
            inv, reason=ser.validated_data["reason"], waived_by=request.user
        )
        record_money_action(
            request=request,
            action="override",
            module="fees",
            target_model="Invoice",
            target_id=updated.id,
            target_repr=updated.invoice_number,
            reason=reason,
        )
        return Response(InvoiceSerializer(updated).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Download bilingual invoice / payment demand slip PDF",
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    @action(detail=True, methods=["get"])
    def pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        inv = self.get_object()
        pdf_bytes = generate_invoice_pdf(inv)
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{inv.invoice_number}.pdf"'
        return response


class DueListView(APIView):
    """Query list of students with outstanding dues and defaulter metrics.

    Batch C §3.1 / D7: the whole-school due list needs
    ``fees.view_collection`` (Admin / Accountant / Clerk). A teacher
    with only ``fees.view`` gets their OWN sections' due status only;
    a student / guardian gets their own / their wards'.
    """

    permission_classes = [IsAuthenticated, CanViewFees]

    @extend_schema(
        summary="List students with overdue or pending fees",
        parameters=[
            OpenApiParameter(
                "class_level_id", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=False
            ),
            OpenApiParameter(
                "section_id", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=False
            ),
            OpenApiParameter("min_due", OpenApiTypes.FLOAT, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: DueListItemSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        inst = getattr(request.user, "institution", None)
        class_id = request.query_params.get("class_level_id")
        section_id = request.query_params.get("section_id")
        min_due_param = request.query_params.get("min_due", "1.00")
        try:
            min_due = Decimal(min_due_param)
        except Exception:
            min_due = Decimal("1.00")

        invoices = (
            Invoice.objects.filter(
                status__in=[
                    InvoiceStatus.ISSUED,
                    InvoiceStatus.OVERDUE,
                    InvoiceStatus.PARTIALLY_PAID,
                ],
                due_amount__gte=min_due,
                is_deleted=False,
            )
            .select_related("student", "enrollment__class_level", "enrollment__section")
            .order_by("student_id")
        )

        if inst:
            invoices = invoices.filter(institution=inst)
        # Batch C: whole-school only with fees.view_collection; otherwise
        # restrict to the caller's visible students (teacher own-section,
        # student own, guardian wards). A teacher without the collection
        # key must never see whole-school totals.
        if not request.user.is_superuser and not CanViewCollection().has_permission(request, self):
            visible = _visible_student_ids(request)
            if visible is None:
                # No collection key and no scope at all: deny the list.
                return Response([], status=status.HTTP_200_OK)
            invoices = invoices.filter(student_id__in=visible)
        if class_id:
            try:
                invoices = invoices.filter(enrollment__class_level_id=UUID(class_id))
            except (ValueError, TypeError):
                invoices = invoices.none()
        if section_id:
            try:
                invoices = invoices.filter(enrollment__section_id=UUID(section_id))
            except (ValueError, TypeError):
                invoices = invoices.none()

        # Aggregate by student
        student_map: dict[str, dict[str, Any]] = {}
        for inv in invoices:
            sid = str(inv.student.id)
            if sid not in student_map:
                enr = inv.enrollment
                c_name = enr.class_level.name if (enr and enr.class_level) else "N/A"
                s_name = enr.section.name if (enr and enr.section) else "N/A"
                r_no = enr.roll_no if enr else None

                student_map[sid] = {
                    "student_id": inv.student.student_id,
                    "student_name_en": inv.student.name_en,
                    "student_name_bn": inv.student.name_bn,
                    "roll_no": r_no,
                    "class_name": c_name,
                    "section_name": s_name,
                    "unpaid_invoice_count": 0,
                    "total_due_amount": Decimal("0.00"),
                    "oldest_overdue_date": inv.due_date,
                }

            student_map[sid]["unpaid_invoice_count"] += 1
            student_map[sid]["total_due_amount"] += inv.due_amount
            if inv.due_date < student_map[sid]["oldest_overdue_date"]:
                student_map[sid]["oldest_overdue_date"] = inv.due_date

        return Response(list(student_map.values()), status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(summary="List all payments"),
    retrieve=extend_schema(summary="Retrieve payment details including line item allocations"),
)
class PaymentViewSet(viewsets.ModelViewSet):
    """Payment records for counter collections and online gateways."""

    queryset = (
        Payment.objects.filter(is_deleted=False)
        .select_related(
            "student",
            "invoice",
            "invoice__enrollment__class_level",
            "invoice__enrollment__section",
            "received_by",
            "receipt",
        )
        .prefetch_related("allocations__invoice_line__fee_head")
    )
    serializer_class = PaymentSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["payment_method", "status", "student", "invoice"]
    search_fields = [
        "transaction_id",
        "gateway_order_id",
        "student__student_id",
        "student__name_en",
        "idempotency_key",
    ]
    ordering_fields = ["payment_date", "amount", "created_at"]

    def get_serializer_class(self) -> Any:
        if self.action == "retrieve":
            return PaymentDetailSerializer
        return PaymentSerializer

    def get_permissions(self) -> list[Any]:
        if self.action == "webhook":
            # Gateway-called: no user auth. The webhook still runs
            # validate_ipn_signature + server-side verification inside
            # complete_online_payment() before anything settles.
            return [AllowAny()]
        if self.action in ["counter", "initiate_online", "verify"]:
            # P0 fix #7: collecting / completing a payment needs
            # fees.collect_payment, or guardian-of-the-student for the
            # payer's own ward — never bare IsAuthenticated().
            return [IsAuthenticated(), CanCollectOrPayAsGuardian()]
        if self.action == "daily_collection":
            # Batch C §3.1: whole-school daily collection is
            # fees.view_collection (teachers lose the whole-school
            # totals they saw by accident via fees.view).
            return [IsAuthenticated(), CanViewCollection()]
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanManageFees()]
        return [IsAuthenticated(), CanViewFeesOrGuardian()]

    # P0 fix #6: direct payment rows are never written through this
    # viewset — a forged POST with status=successful used to bypass the
    # service entirely. Counter / online / refund flows own all writes.
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("payment creation")

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("payment update")

    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("payment update")

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("payment deletion")

    def get_queryset(self) -> Any:
        user = self.request.user
        qs = super().get_queryset()
        channel = (self.request.query_params.get("channel") or "").strip().lower()
        if channel == "online":
            qs = qs.filter(
                payment_method__in=[
                    PaymentMethod.SSLCOMMERZ,
                    PaymentMethod.BKASH,
                    PaymentMethod.NAGAD,
                    PaymentMethod.ROCKET,
                    PaymentMethod.AAMARPAY,
                ]
            )
        elif channel == "bank":
            qs = qs.filter(payment_method=PaymentMethod.BANK)
        elif channel == "online_or_bank":
            qs = qs.filter(
                payment_method__in=[
                    PaymentMethod.BANK,
                    PaymentMethod.SSLCOMMERZ,
                    PaymentMethod.BKASH,
                    PaymentMethod.NAGAD,
                    PaymentMethod.ROCKET,
                    PaymentMethod.AAMARPAY,
                ]
            )
        elif channel == "cash":
            qs = qs.filter(payment_method=PaymentMethod.CASH)

        if not user or not user.is_authenticated:
            return qs.none()
        if user.is_superuser:
            return qs
        # Batch C §2.4/D7: teachers get NO payment rows at all (due
        # status lives on invoices); students see their own; guardians
        # their wards. include_transactions=False enforces that.
        visible = _visible_student_ids(self.request, include_transactions=False)
        if visible is None:
            return qs
        if not visible:
            return qs.none()
        return qs.filter(student_id__in=visible)

    @extend_schema(
        summary="Record a manual counter payment (Cash, Bank, Cheque, POS)",
        request=CounterPaymentSerializer,
        responses={201: PaymentDetailSerializer},
    )
    @action(detail=False, methods=["post"], url_path="counter")
    def counter(self, request: Request) -> Response:
        assert isinstance(request.user, User)
        ser = CounterPaymentSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        # P0 fix #8: student + invoice are scoped to the caller's
        # institution, invoice.student must equal student (enforced by
        # the lookup itself — a mismatch is a 404), and the caller must
        # be staff with fees.collect_payment or guardian of this student.
        student = _scoped_student(request, d["student_id"])
        invoice = None
        if d.get("invoice_id"):
            invoice = _scoped_invoice(request, d["invoice_id"], student=student)

        # Batch C §5.1: mandatory reason + super-admin TOTP, validated
        # BEFORE the money moves; audit row recorded AFTER success.
        reason = validate_money_action_request(request)

        # Amount is validated against the invoice due inside the service:
        # allocation is capped at due_amount and any surplus is credited
        # to the student's advance balance (never silently dropped).
        payment = record_counter_payment(
            institution=student.institution,
            collected_by=request.user,
            student=student,
            amount=d["amount"],
            payment_method=d.get("payment_method", PaymentMethod.CASH),
            invoice=invoice,
            idempotency_key=d.get("idempotency_key") or None,
            bank_name=d.get("bank_name", ""),
            branch_name=d.get("branch_name", ""),
            bank_receipt_number=d.get("bank_receipt_number", ""),
            paid_by_name=d.get("paid_by_name", ""),
            payment_date=d.get("payment_date"),
            cheque_no=d.get("cheque_no", ""),
            cheque_date=d.get("cheque_date"),
            pos_approval_code=d.get("pos_approval_code", ""),
            notes=d.get("notes", ""),
        )
        record_money_action(
            request=request,
            action="create",
            module="fees",
            target_model="Payment",
            target_id=payment.id,
            target_repr=str(getattr(payment, "transaction_id", "") or ""),
            reason=reason,
        )
        return Response(PaymentDetailSerializer(payment).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Initiate an online payment session (bKash, Nagad, SSLCommerz, aamarPay)",
        request=OnlinePaymentInitiateSerializer,
        responses={200: OnlinePaymentInitiateResponseSerializer},
    )
    @action(detail=False, methods=["post"], url_path="initiate-online")
    def initiate_online(self, request: Request) -> Response:
        assert isinstance(request.user, User)
        ser = OnlinePaymentInitiateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        # P0 fix #8: invoice scoped to the caller's institution; caller
        # must be staff with fees.collect_payment or guardian of the
        # invoice's student. The amount is NEVER client-supplied: the
        # service charges invoice.due_amount (server truth).
        invoice = _scoped_invoice(request, d["invoice_id"])
        urls = {
            "success_url": d.get("success_url")
            or request.build_absolute_uri("/api/v1/fees/payments/callback/success/"),
            "fail_url": d.get("fail_url")
            or request.build_absolute_uri("/api/v1/fees/payments/callback/fail/"),
            "cancel_url": d.get("cancel_url")
            or request.build_absolute_uri("/api/v1/fees/payments/callback/cancel/"),
        }
        res = initiate_online_payment(
            invoice=invoice,
            payment_method=d["payment_method"],
            urls=urls,
            payer_user=request.user,
        )
        return Response(
            OnlinePaymentInitiateResponseSerializer(res).data, status=status.HTTP_200_OK
        )

    @extend_schema(
        summary="Verify and finalize an online payment transaction",
        request=OnlinePaymentVerifySerializer,
        responses={200: PaymentDetailSerializer},
    )
    @action(detail=False, methods=["post"], url_path="verify")
    def verify(self, request: Request) -> Response:
        ser = OnlinePaymentVerifySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        # P0 fix #8: the payment must belong to the caller's institution
        # and the caller must be staff with fees.collect_payment or
        # guardian of the payment's student. Any authenticated user could
        # previously complete anyone's payment by id.
        payment = _scoped_payment(request, d["payment_id"])

        # P0 fix #9: pass the FULL gateway payload to the adapter, not
        # just the serializer's stripped fields. The adapters need
        # status / trxID / pay_status / bank_tran_id / issuer_payment_ref
        # / val_id / tran_id / paymentID to query the gateway server.
        # Validated fields win over the raw payload on conflict.
        raw = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        verification_params = {
            **raw,
            **{k: (str(v) if isinstance(v, UUID) else v) for k, v in d.items()},
        }
        try:
            completed_payment = complete_online_payment(
                payment, verification_params=verification_params
            )
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(PaymentDetailSerializer(completed_payment).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Public gateway webhook / IPN callback",
        parameters=[
            OpenApiParameter(
                name="gateway",
                type=str,
                location=OpenApiParameter.PATH,
                description="Gateway identifier (sslcommerz, bkash, nagad, aamarpay)",
            )
        ],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(
        detail=False,
        methods=["post"],
        url_path=r"webhook/(?P<gateway>[^/.]+)",
        permission_classes=[AllowAny],
    )
    def webhook(self, request: Request, gateway: str | None = None) -> Response:
        if not gateway:
            return Response({"error": "Gateway not specified"}, status=status.HTTP_400_BAD_REQUEST)

        # P0: AllowAny is correct here (gateway-called, no user session)
        # but it is NOT trust: validate_ipn_signature() must do signature
        # and/or server validation (gateway slice), and
        # complete_online_payment() re-validates server-side and compares
        # the validated amount before anything settles.
        adapter = get_gateway_adapter(gateway)
        payload = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        if not adapter.validate_ipn_signature(payload):
            # BEHAVIOUR CHANGE (P0 tests pin it): an invalid / forged
            # callback now answers 200 {"status": "ignored"} instead of
            # 400. A 400 makes gateways retry a callback that can never
            # succeed; the payment is never settled either way, and the
            # rejection is logged for ops to see.
            logger.warning(
                "Webhook %s ignored: IPN signature/server validation failed " "for tran_id=%r.",
                gateway,
                payload.get("tran_id"),
            )
            return Response({"status": "ignored"}, status=status.HTTP_200_OK)

        # P0 fix #3: tran_id-first lookup (see _find_webhook_payment). A
        # forged IPN using the sessionkey as tran_id must NOT match.
        payment = _find_webhook_payment(payload)
        if not payment:
            logger.warning(
                "Webhook %s ignored: no pending payment for callback "
                "tran_id=%r gateway_order_id=%r.",
                gateway,
                payload.get("tran_id"),
                payload.get("paymentID") or payload.get("order_id"),
            )
            return Response({"status": "ignored"}, status=status.HTTP_200_OK)

        try:
            complete_online_payment(payment, verification_params=payload)
        except DjangoValidationError as exc:
            # Verification failed / amount mismatch / held for review.
            # Nothing was settled (the service layer persists the review
            # flag and leaves the payment PENDING). 200, not an error:
            # the gateway must not retry a payment a human has to review,
            # and a FAILED-after-60-minutes decision belongs to reconcile.
            payment.refresh_from_db()
            if payment.status == PaymentStatus.FAILED:
                return Response(
                    {"status": "verification_failed", "detail": str(exc)},
                    status=status.HTTP_200_OK,
                )
            return Response(
                {"status": "needs_review", "detail": str(exc)},
                status=status.HTTP_200_OK,
            )
        return Response({"status": "accepted"}, status=status.HTTP_200_OK)

    @extend_schema(exclude=True)
    @action(
        detail=False,
        methods=["get", "post"],
        url_path=r"callback/(?P<outcome>success|fail|cancel)",
        permission_classes=[AllowAny],
    )
    def callback(self, request: Request, outcome: str = "success") -> HttpResponse:
        """Handle browser/WebView redirect callbacks from payment gateways."""
        raw_data = (
            request.data.dict() if hasattr(request.data, "dict") else dict(request.data or {})
        )
        params = {**request.query_params.dict(), **raw_data}
        payment_ref = str(params.get("tran_id") or params.get("payment_id") or "").strip()

        if outcome == "success" and payment_ref:
            payment = Payment.objects.filter(id=payment_ref).first()
            if payment and payment.status != PaymentStatus.SUCCESSFUL:
                try:
                    complete_online_payment(payment, verification_params=params)
                except DjangoValidationError as exc:
                    logger.warning(
                        "Gateway callback verification held/failed for payment %s: %s",
                        payment_ref,
                        exc,
                    )

        title = (
            "Payment Successful"
            if outcome == "success"
            else ("Payment Cancelled" if outcome == "cancel" else "Payment Failed")
        )
        color = (
            "#059669" if outcome == "success" else ("#d97706" if outcome == "cancel" else "#dc2626")
        )
        html = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{title}</title></head>"
            "<body style='font-family:sans-serif;display:flex;align-items:center;"
            "justify-content:center;min-height:100vh;margin:0;background:#f8fafc;'>"
            "<div style='text-align:center;padding:24px;background:#fff;border-radius:12px;"
            "box-shadow:0 2px 12px rgba(0,0,0,0.06);max-width:340px;'>"
            f"<h2 style='color:{color};margin:0 0 8px;'>{title}</h2>"
            "<p style='color:#475569;font-size:14px;margin:0;'>"
            "Returning to School Management App..."
            "</p></div></body></html>"
        )
        return HttpResponse(html, content_type="text/html", status=200)

    @extend_schema(
        summary="Daily collection report grouped by payment method",
        parameters=[
            OpenApiParameter(name="date", type=str, description="YYYY-MM-DD (defaults to today)"),
        ],
        responses={200: DailyCollectionReportSerializer},
    )
    @action(detail=False, methods=["get"], url_path="daily-collection")
    def daily_collection(self, request: Request) -> Response:
        date_str = request.query_params.get("date")
        target_date = parse_date(date_str) if date_str else timezone.now().date()
        if not target_date:
            target_date = timezone.now().date()

        qs = self.get_queryset().filter(
            status=PaymentStatus.SUCCESSFUL,
            payment_date__date=target_date,
        )

        total_collected = qs.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        payment_count = qs.count()

        by_method_qs = (
            qs.values("payment_method")
            .annotate(total=Sum("amount"), count=Count("id"))
            .order_by("payment_method")
        )
        by_method = {
            item["payment_method"]: {
                "total": str(item["total"]),
                "count": item["count"],
            }
            for item in by_method_qs
        }

        report_data = {
            "date": target_date,
            "total_collected": total_collected,
            "payment_count": payment_count,
            "by_method": by_method,
        }
        return Response(
            DailyCollectionReportSerializer(report_data).data, status=status.HTTP_200_OK
        )


@extend_schema_view(
    list=extend_schema(summary="List all issued money receipts"),
    retrieve=extend_schema(summary="Retrieve money receipt details"),
)
class MoneyReceiptViewSet(viewsets.ReadOnlyModelViewSet):
    """Official issued money receipts."""

    queryset = MoneyReceipt.objects.filter(is_deleted=False).select_related(
        "student", "payment", "issued_by"
    )
    serializer_class = MoneyReceiptSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["student", "is_cancelled"]
    search_fields = ["receipt_number", "student__student_id", "student__name_en"]
    ordering_fields = ["issued_at", "total_amount"]

    def get_permissions(self) -> list[Any]:
        # Batch C: was bare [IsAuthenticated()] — queryset-only
        # protection. Now a real permission class (fees.view or guardian).
        return [IsAuthenticated(), CanViewFeesOrGuardian()]

    def get_queryset(self) -> Any:
        user = self.request.user
        qs = super().get_queryset()
        if not user or not user.is_authenticated:
            return qs.none()
        if user.is_superuser:
            return qs
        visible = _visible_student_ids(self.request, include_transactions=False)
        if visible is None:
            return qs
        if not visible:
            return qs.none()
        return qs.filter(student_id__in=visible)

    @extend_schema(summary="Download or view Money Receipt PDF")
    @action(detail=True, methods=["get"], url_path="pdf")
    def pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        receipt = self.get_object()
        pdf_bytes = generate_money_receipt_pdf(receipt)
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{receipt.receipt_number}.pdf"'
        return response


@extend_schema_view(
    list=extend_schema(summary="List student advance balances"),
    retrieve=extend_schema(summary="Retrieve student advance balance and transaction ledger"),
)
class AdvanceBalanceViewSet(viewsets.ReadOnlyModelViewSet):
    """Student advance balances and credit ledgers."""

    queryset = AdvanceBalance.objects.select_related("student").prefetch_related("transactions")
    serializer_class = AdvanceBalanceSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["student__student_id", "student__name_en"]
    ordering_fields = ["current_balance", "updated_at"]

    def get_permissions(self) -> list[Any]:
        if self.action == "apply_to_invoice":
            # P0 fix #7: applying advance balance moves money, so it
            # needs fees.collect_payment or guardian-of-the-student.
            return [IsAuthenticated(), CanCollectOrPayAsGuardian()]
        # Batch C: was bare [IsAuthenticated()] for list/retrieve.
        return [IsAuthenticated(), CanViewFeesOrGuardian()]

    def get_queryset(self) -> Any:
        user = self.request.user
        qs = super().get_queryset()
        if not user or not user.is_authenticated:
            return qs.none()
        if user.is_superuser:
            return qs
        visible = _visible_student_ids(self.request, include_transactions=False)
        if visible is None:
            return qs
        if not visible:
            return qs.none()
        return qs.filter(student_id__in=visible)

    @extend_schema(
        summary="Apply available advance balance to pay an invoice",
        request=ApplyAdvanceSerializer,
        responses={200: AdvanceBalanceSerializer},
    )
    @action(detail=True, methods=["post"], url_path="apply")
    def apply_to_invoice(self, request: Request, pk: str | None = None) -> Response:
        advance = self.get_object()
        ser = ApplyAdvanceSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        # P0 fix #8: invoice scoped to the caller's institution, and the
        # cross-link invoice.student == advance.student is enforced
        # (a mismatch is a 404). Caller must be staff with
        # fees.collect_payment or guardian of this student.
        invoice = _scoped_invoice(request, d["invoice_id"])
        if invoice.student_id != advance.student_id:
            raise Http404("Invoice not found.")
        if not (_can_collect(request) or is_guardian_of_student(request.user, advance.student)):
            raise Http404("Invoice not found.")
        apply_advance_to_invoice(
            student=advance.student,
            invoice=invoice,
            amount=d["amount"],
            # Minor fix: record who applied the advance so the receipt
            # carries issued_by (the service accepts applied_by but the
            # old view never passed it).
            applied_by=request.user,
        )
        advance.refresh_from_db()
        return Response(AdvanceBalanceSerializer(advance).data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(summary="List all refund requests"),
    retrieve=extend_schema(summary="Retrieve refund request details"),
)
class RefundViewSet(viewsets.ModelViewSet):
    """Refund requests, approval, and processing workflow."""

    queryset = Refund.objects.filter(is_deleted=False).select_related(
        "payment", "student", "requested_by", "approved_by"
    )
    serializer_class = RefundSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["status", "student", "payment"]
    search_fields = ["student__student_id", "payment__transaction_id", "reason"]
    ordering_fields = ["created_at", "amount"]

    def get_permissions(self) -> list[Any]:
        if self.action == "create":
            # P0 fix #7: requesting a refund needs fees.refund, or
            # guardian-of-the-student (a guardian may ask for a refund
            # of their ward's payment; staff approve it).
            return [IsAuthenticated(), CanRequestRefund()]
        if self.action in ["approve", "reject", "process"]:
            return [IsAuthenticated(), CanRefundPayment()]
        if self.action in ["update", "partial_update", "destroy"]:
            return [IsAuthenticated(), CanRefundPayment()]
        return [IsAuthenticated(), CanViewFeesOrGuardian()]

    # P0 fix #6: refund rows are never edited directly; amount/status
    # change only through request / approve / reject / process.
    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("refund update")

    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("refund update")

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        _direct_write_denied("refund deletion")

    def get_queryset(self) -> Any:
        user = self.request.user
        qs = super().get_queryset()
        if not user or not user.is_authenticated:
            return qs.none()
        if user.is_superuser:
            return qs
        visible = _visible_student_ids(self.request, include_transactions=False)
        if visible is None:
            return qs
        if not visible:
            return qs.none()
        return qs.filter(student_id__in=visible)

    @extend_schema(
        summary="Submit a refund request for a completed payment",
        request=RefundCreateSerializer,
        responses={201: RefundSerializer},
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        assert isinstance(request.user, User)
        ser = RefundCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        # P0 fix #8: payment scoped to the caller's institution; caller
        # must be staff with fees.refund or guardian of the student.
        # (create() itself stays: it is service-backed via request_refund,
        # not a direct row write.)
        payment = _scoped_payment(request, d["payment_id"], staff_check=_can_refund)
        refund = request_refund(
            payment=payment,
            amount=d["amount"],
            reason=d["reason"],
            requested_by=request.user,
        )
        return Response(RefundSerializer(refund).data, status=status.HTTP_201_CREATED)

    @extend_schema(summary="Approve a pending refund request", responses={200: RefundSerializer})
    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request: Request, pk: str | None = None) -> Response:
        assert isinstance(request.user, User)
        refund = self.get_object()
        # Batch C: staff-only access (a guardian must never approve
        # their own refund) AND Super-Admin-only decision (D5 — Admin
        # may request / process, never approve). Reason + TOTP (§5.1)
        # validated before the service runs; audit row after success.
        _check_refund_access(request, refund, staff_only=True)
        if not is_super_admin(request.user):
            raise PermissionDenied("Only a Super Admin may approve a refund.")
        reason = validate_money_action_request(request)
        approved = approve_refund(refund=refund, approved_by=request.user)
        record_money_action(
            request=request,
            action="approve",
            module="fees",
            target_model="Refund",
            target_id=refund.id,
            target_repr=f"Refund ৳{refund.amount} for {refund.student_id}",
            reason=reason,
        )
        return Response(RefundSerializer(approved).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Reject a pending refund request",
        request=RefundRejectSerializer,
        responses={200: RefundSerializer},
    )
    @action(detail=True, methods=["post"], url_path="reject")
    def reject(self, request: Request, pk: str | None = None) -> Response:
        assert isinstance(request.user, User)
        refund = self.get_object()
        # Batch C: staff-only access + Super-Admin-only decision (D5),
        # same as approve. The rejection_reason doubles as the §5.1
        # money reason; TOTP still required for super-admins.
        _check_refund_access(request, refund, staff_only=True)
        if not is_super_admin(request.user):
            raise PermissionDenied("Only a Super Admin may reject a refund.")
        reason = validate_money_action_request(request)
        ser = RefundRejectSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        rejected = reject_refund(
            refund=refund,
            rejected_by=request.user,
            rejection_reason=d["rejection_reason"],
        )
        record_money_action(
            request=request,
            action="reject",
            module="fees",
            target_model="Refund",
            target_id=refund.id,
            target_repr=f"Refund ৳{refund.amount} for {refund.student_id}",
            reason=reason,
        )
        return Response(RefundSerializer(rejected).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="Execute and process an approved refund (unwinding invoice allocations)",
        responses={200: RefundSerializer},
    )
    @action(detail=True, methods=["post"], url_path="process")
    def process(self, request: Request, pk: str | None = None) -> Response:
        assert isinstance(request.user, User)
        refund = self.get_object()
        # Batch C: staff-only access (guardian can never process);
        # requester != approver != processor is enforced in the refund
        # service. Reason + TOTP (§5.1) validated before execution.
        _check_refund_access(request, refund, staff_only=True)
        reason = validate_money_action_request(request)
        processed = process_refund(refund=refund, processed_by=request.user)
        record_money_action(
            request=request,
            action="update",
            module="fees",
            target_model="Refund",
            target_id=refund.id,
            target_repr=f"Refund ৳{refund.amount} for {refund.student_id}",
            reason=reason,
        )
        return Response(RefundSerializer(processed).data, status=status.HTTP_200_OK)
