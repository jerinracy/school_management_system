"""Core payment collection, allocation, online gateway verification, and advance balances.

P0 hardening (Batch A, 2026-12-04 — DRAFT, sandbox only). See the P0 plan
(~/workspace/your_files/p0-payment-blockers-plan.md) and the analysis
§4 P0 #1-7, §8.4. Rules enforced here:

* Server validation is the only source of truth. ``complete_online_payment``
  settles only when the gateway adapter's server-side ``verify()`` returns
  ``is_valid=True`` AND a server-validated amount is present and equals
  ``payment.amount`` exactly (initiate always charges the full invoice due,
  so there is no legitimate partial online payment in this flow).
  A mismatch — or a verification result with no validated amount — never
  settles: the payment stays PENDING, is flagged for manual review in
  ``gateway_payload`` (``amount_mismatch`` / ``amount_unverified`` /
  ``needs_manual_review``), and a ``ValidationError`` is raised.
* ``completed_at`` (gateway-confirmed time) is set ONLY here, on successful
  server verification / webhook. ``payment_date`` is the initiation time
  and is never overwritten. (``Payment.completed_at`` is added by the
  models slice: migration 0003_payment_completed_at, nullable DateTimeField.)
* Review / failure flags are persisted in their OWN transaction BEFORE any
  ``ValidationError`` is raised. Raising inside the settlement transaction
  would roll the flag back — the old code marked FAILED and then raised, so
  the FAILED status never persisted and the payment silently stayed PENDING
  with no audit trail.
* A failed verification (``is_valid=False``) does NOT mark the payment
  FAILED here. The adapter collapses "gateway unreachable" and "gateway
  said INVALID" into the same ``is_valid=False``, so this layer cannot tell
  a transient outage from a definitive rejection. The payment stays PENDING
  with the failure recorded in ``gateway_payload``; the reconciliation task
  (``apps/fees/tasks.py``) owns the FAILED transition, and only after
  server validation was actually attempted with a real ``val_id`` and
  returned a definitive failure on a payment older than 60 minutes.
* ``initiate_online_payment`` stores the merchant order id
  (``str(payment.id)`` for SSLCommerz/aamarPay; gateway paymentID for
  bKash) in ``gateway_order_id`` and the gateway session token separately
  (``session_id`` in ``gateway_payload``) — never the sessionkey as the
  order id. See ``apps/fees/gateways/base.py`` for the one scheme.
* The ``val_id`` used for validation is stored in ``gateway_payload``
  at verify/webhook time so reconciliation can re-validate with it later.
  A sessionkey is never a ``val_id``.

Adapter contract relied on here (gateway slice, ``apps/fees/gateways/``):
``verify()`` returns ``is_valid``, ``transaction_id``, ``validated_amount``
(amount the gateway server reports, as a string, when validation succeeded)
and ``raw_data`` = the gateway server's response, never caller params.
On amount mismatch the adapters return ``is_valid=False`` with an
``error_message`` starting "Validated amount does not match"; this module
also sniffs that message so a real-but-wrong-amount payment is held for
review instead of being failed — see ``_detect_amount_mismatch``. The
adapters should ideally return ``validated_amount`` (and a machine-readable
reason) on invalid results too; until then the message sniffing stands.
"""

import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.fees.gateways.gateway_factory import get_gateway_adapter
from apps.fees.models import (
    AdvanceBalance,
    AdvanceTransaction,
    AdvanceTransactionType,
    Invoice,
    InvoiceStatus,
    MoneyReceipt,
    Payment,
    PaymentAllocation,
    PaymentMethod,
    PaymentStatus,
)
from apps.fees.services.receipt_service import create_or_update_receipt_pdf, get_next_receipt_number
from apps.institutions.models import Institution
from apps.students.models import Student

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# P0 helpers: validated-amount handling for complete_online_payment.
# ---------------------------------------------------------------------------

_AMOUNT_MISMATCH_MESSAGE = "Validated amount does not match"
_AMOUNT_KEYS = ("amount", "total_amount", "paid_amount", "transaction_amount", "amount_paid")
_MISMATCH_AMOUNT_RE = re.compile(r"""gateway=['"]([^'"]+)['"]""")


def _parse_amount(value: Any) -> Decimal | None:
    """Parse a gateway amount to Decimal, or None if missing/unparsable.

    An unparsable amount is never treated as a match — it is a review hold.
    """
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, AttributeError):
        return None


def _extract_validated_amount(ver_result: dict[str, Any]) -> Decimal | None:
    """Return the gateway-validated amount from a verify() result, or None.

    Preferred source is the adapter's explicit ``validated_amount`` (taken
    from the gateway server's validation response). Fallback is an amount
    key inside ``raw_data`` — but only when ``raw_data`` is the gateway
    server response (the adapter contract); a caller-params echo must never
    be trusted as a validated amount, so adapters must not put caller
    params in ``raw_data`` on success.
    """
    amount = _parse_amount(ver_result.get("validated_amount"))
    if amount is not None:
        return amount
    raw = ver_result.get("raw_data") or {}
    if isinstance(raw, dict):
        for key in _AMOUNT_KEYS:
            amount = _parse_amount(raw.get(key))
            if amount is not None:
                return amount
    return None


def _extract_val_id(verification_params: dict[str, Any], ver_result: dict[str, Any]) -> str:
    """Return the real gateway ``val_id`` for this verification, or "".

    The ``val_id`` comes from the callback params or from the gateway
    server's validation response. It is NEVER the sessionkey /
    ``gateway_order_id`` — reconciliation must re-validate with this value.
    """
    raw = ver_result.get("raw_data") or {}
    for source in (verification_params, raw if isinstance(raw, dict) else {}):
        val_id = source.get("val_id")
        if val_id:
            return str(val_id)
    return ""


def _detect_amount_mismatch(ver_result: dict[str, Any]) -> tuple[bool, Decimal | None]:
    """Detect an adapter-reported amount mismatch on an invalid result.

    The adapters return ``is_valid=False`` with ``raw_data`` = caller params
    (not the server data) when the server-validated amount differs, so the
    validated amount is not available as a field. The only signal is the
    adapter's error message, which starts "Validated amount does not match"
    and embeds the gateway amount as ``gateway='<amount>'``. Best effort:
    returns (True, amount-or-None) on a mismatch, (False, None) otherwise.
    """
    error_message = str(ver_result.get("error_message") or "")
    if _AMOUNT_MISMATCH_MESSAGE not in error_message:
        return False, None
    amount: Decimal | None = None
    match = _MISMATCH_AMOUNT_RE.search(error_message)
    if match:
        amount = _parse_amount(match.group(1))
    return True, amount


# Keys that identify this payment / session. They are set at initiation
# from server-side values and must never be overwritten by a callback's
# (caller-supplied) payload — on the invalid path ``raw_data`` IS the
# caller params, so a forged tran_id/sessionkey must not rewrite them.
_PROTECTED_PAYLOAD_KEYS = ("tran_id", "session_id", "gateway_order_id")


def _merge_gateway_payload(
    existing: dict[str, Any] | None,
    raw_data: Any,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge stored payload + gateway server data + P0 flags.

    Stored keys survive (session info, previously stored ``val_id``);
    server data wins on conflict; P0 flags win over both. ``None`` extra
    values are dropped so the payload never gains null noise. The
    protected identity keys above are always restored from the stored
    payload, so callback data can never rewrite them.
    """
    merged: dict[str, Any] = dict(existing or {})
    if isinstance(raw_data, dict):
        merged.update(raw_data)
    for key in _PROTECTED_PAYLOAD_KEYS:
        if existing and key in existing:
            merged[key] = existing[key]
    if extra:
        merged.update({k: v for k, v in extra.items() if v is not None})
    return merged


def _allocate_payment_to_invoice(
    payment: Payment,
    invoice: Invoice,
    allocation_amount: Decimal,
) -> None:
    """Distribute allocation amount across invoice lines."""
    remaining = allocation_amount
    allocations = []

    lines = list(invoice.lines.filter(payable_amount__gt=Decimal("0.00")).order_by("id"))
    for line in lines:
        if remaining <= Decimal("0.00"):
            break
        unpaid = line.payable_amount - line.paid_amount
        if unpaid <= Decimal("0.00"):
            continue

        to_allocate = min(remaining, unpaid)
        line.paid_amount += to_allocate
        line.save(update_fields=["paid_amount"])

        allocations.append(
            PaymentAllocation(
                institution=payment.institution,
                payment=payment,
                invoice=invoice,
                invoice_line=line,
                allocated_amount=to_allocate,
            )
        )
        remaining -= to_allocate

    # If any remaining amount not mapped to specific lines, allocate to general invoice
    if remaining > Decimal("0.00"):
        allocations.append(
            PaymentAllocation(
                institution=payment.institution,
                payment=payment,
                invoice=invoice,
                invoice_line=None,
                allocated_amount=remaining,
            )
        )

    if allocations:
        PaymentAllocation.objects.bulk_create(allocations)


def credit_student_advance(
    student: Student,
    amount: Decimal,
    payment: Payment | None = None,
    invoice: Invoice | None = None,
    description: str = "Advance Balance Credit",
) -> AdvanceBalance:
    """Credit student's advance balance ledger."""
    with transaction.atomic():
        adv, _ = AdvanceBalance.objects.select_for_update().get_or_create(
            institution=student.institution,
            student=student,
            defaults={"current_balance": Decimal("0.00")},
        )
        adv.current_balance += amount
        adv.save(update_fields=["current_balance"])

        AdvanceTransaction.objects.create(
            institution=student.institution,
            advance_balance=adv,
            payment=payment,
            invoice=invoice,
            amount=amount,
            balance_after=adv.current_balance,
            transaction_type=AdvanceTransactionType.CREDIT_DEPOSIT,
            description=description,
        )
        return adv


def debit_student_advance(
    student: Student,
    amount: Decimal,
    invoice: Invoice | None = None,
    description: str = "Invoice Payment from Advance",
) -> AdvanceBalance:
    """Debit student's advance balance ledger."""
    with transaction.atomic():
        adv = AdvanceBalance.objects.select_for_update().get(
            institution=student.institution,
            student=student,
        )
        if adv.current_balance < amount:
            raise ValidationError(
                f"Insufficient advance balance (৳{adv.current_balance}) for requested debit (৳{amount})."
            )
        adv.current_balance -= amount
        adv.save(update_fields=["current_balance"])

        AdvanceTransaction.objects.create(
            institution=student.institution,
            advance_balance=adv,
            invoice=invoice,
            amount=-amount,
            balance_after=adv.current_balance,
            transaction_type=AdvanceTransactionType.DEBIT_INVOICE,
            description=description,
        )
        return adv


def _settle_invoice_counter_payment(
    invoice: Invoice,
    amount: Decimal,
    now: Any,
) -> tuple[Invoice, Decimal, Decimal]:
    """Lock invoice and record payment settlement, returning allocation and surplus amounts."""
    locked_inv = Invoice.objects.select_for_update().prefetch_related("lines").get(id=invoice.id)
    # P0 scope note (analysis P1 #20, pinned by test): DRAFT invoices are
    # NOT blocked here. Blocking DRAFT from payment is a separate, later
    # fix — do not change this check in the P0 batch.
    if locked_inv.status in [InvoiceStatus.PAID, InvoiceStatus.CANCELLED]:
        raise ValidationError(
            f"Invoice {locked_inv.invoice_number} cannot accept payments (Status: {locked_inv.status})."
        )

    # Check if overpaying invoice -> surplus goes to advance balance
    if amount > locked_inv.due_amount:
        allocated_to_invoice = locked_inv.due_amount
        surplus_amount = amount - locked_inv.due_amount
    else:
        allocated_to_invoice = amount
        surplus_amount = Decimal("0.00")

    locked_inv.paid_amount += allocated_to_invoice
    locked_inv.due_amount = max(Decimal("0.00"), locked_inv.total_payable - locked_inv.paid_amount)
    if locked_inv.due_amount == Decimal("0.00"):
        locked_inv.status = InvoiceStatus.PAID
        locked_inv.paid_date = now.date()
    else:
        locked_inv.status = InvoiceStatus.PARTIALLY_PAID
    locked_inv.save(
        update_fields=["paid_amount", "due_amount", "status", "paid_date", "updated_at"]
    )
    return locked_inv, allocated_to_invoice, surplus_amount


def _build_counter_payload(
    bank_name: str,
    cheque_no: str,
    cheque_date: date | None,
    pos_approval_code: str,
) -> dict[str, Any]:
    """Assemble dictionary of offline payment gateway tracking metadata."""
    payload: dict[str, Any] = {}
    if bank_name:
        payload["bank_name"] = bank_name
    if cheque_no:
        payload["cheque_no"] = cheque_no
    if cheque_date:
        payload["cheque_date"] = str(cheque_date)
    if pos_approval_code:
        payload["pos_approval_code"] = pos_approval_code
    return payload


def record_counter_payment(
    student: Student,
    amount: Decimal,
    invoice: Invoice | None = None,
    payment_method: str = PaymentMethod.CASH,
    received_by: User | None = None,
    collected_by: User | None = None,
    institution: Institution | None = None,
    idempotency_key: str | None = None,
    transaction_id: str = "",
    bank_name: str = "",
    branch_name: str = "",
    bank_receipt_number: str = "",
    paid_by_name: str = "",
    payment_date: date | None = None,
    cheque_no: str = "",
    cheque_date: date | None = None,
    pos_approval_code: str = "",
    notes: str = "",
) -> Payment:
    """Record in-person counter cash or bank deposit payment with atomic allocations."""
    if amount <= Decimal("0.00"):
        raise ValidationError("Payment amount must be greater than zero.")

    receiver = received_by or collected_by
    inst = institution or student.institution
    now = timezone.now()
    idem_key = idempotency_key or ""

    with transaction.atomic():
        if idem_key:
            existing = Payment.objects.filter(
                institution=inst,
                idempotency_key=idem_key,
                is_deleted=False,
            ).first()
            if existing:
                return existing

        surplus_amount = Decimal("0.00")
        allocated_to_invoice = amount

        if invoice:
            invoice, allocated_to_invoice, surplus_amount = _settle_invoice_counter_payment(
                invoice, amount, now
            )

        if not transaction_id:
            if bank_receipt_number:
                transaction_id = bank_receipt_number
            else:
                prefix = payment_method.upper()
                transaction_id = f"{prefix}_{now.strftime('%Y%m%d%H%M%S')}"

        effective_payment_dt = now
        if payment_date is not None:
            from datetime import datetime, time

            effective_payment_dt = timezone.make_aware(datetime.combine(payment_date, time.min))

        gateway_payload = _build_counter_payload(
            bank_name, cheque_no, cheque_date, pos_approval_code
        )

        payment = Payment.objects.create(
            institution=inst,
            student=student,
            invoice=invoice,
            payment_method=payment_method,
            amount=amount,
            status=PaymentStatus.SUCCESSFUL,
            transaction_id=transaction_id,
            idempotency_key=idem_key or f"CTR-KEY-{student.id}-{now.timestamp()}",
            payment_date=effective_payment_dt,
            # Batch C: counter receipt IS the completion — the server
            # itself records the successful payment, so completed_at is
            # set here. Without it the Batch C accountant counter screen
            # (success = status successful + non-null completed_at, same
            # rule as Batch B checkout) could never show success for a
            # settled counter payment.
            completed_at=now,
            received_by=receiver,
            gateway_payload=gateway_payload,
            bank_name=bank_name,
            branch_name=branch_name,
            bank_receipt_number=bank_receipt_number,
            paid_by_name=paid_by_name,
            notes=notes,
        )

        if invoice and allocated_to_invoice > Decimal("0.00"):
            _allocate_payment_to_invoice(payment, invoice, allocated_to_invoice)

        if surplus_amount > Decimal("0.00"):
            credit_student_advance(
                student=student,
                amount=surplus_amount,
                payment=payment,
                invoice=invoice,
                description=f"Surplus credit from Invoice {invoice.invoice_number if invoice else 'Deposit'}",
            )

        receipt_num = get_next_receipt_number(inst, now.year)
        receipt = MoneyReceipt.objects.create(
            institution=inst,
            receipt_number=receipt_num,
            payment=payment,
            student=student,
            total_amount=amount,
            issued_at=now,
            issued_by=receiver,
        )
        create_or_update_receipt_pdf(receipt)

        return payment


def apply_advance_to_invoice(
    student: Student,
    invoice: Invoice,
    amount: Decimal | None = None,
    applied_by: User | None = None,
) -> Payment:
    """Utilize existing student advance balance to settle invoice dues."""
    institution = student.institution
    now = timezone.now()

    with transaction.atomic():
        locked_inv = (
            Invoice.objects.select_for_update().prefetch_related("lines").get(id=invoice.id)
        )
        if locked_inv.due_amount <= Decimal("0.00"):
            raise ValidationError(f"Invoice {locked_inv.invoice_number} has zero outstanding dues.")

        to_apply = amount or locked_inv.due_amount
        to_apply = min(to_apply, locked_inv.due_amount)

        # Debit advance balance (validates sufficient funds)
        debit_student_advance(
            student=student,
            amount=to_apply,
            invoice=locked_inv,
            description=f"Settled Invoice {locked_inv.invoice_number}",
        )

        locked_inv.paid_amount += to_apply
        locked_inv.due_amount = max(
            Decimal("0.00"), locked_inv.total_payable - locked_inv.paid_amount
        )
        if locked_inv.due_amount == Decimal("0.00"):
            locked_inv.status = InvoiceStatus.PAID
            locked_inv.paid_date = now.date()
        else:
            locked_inv.status = InvoiceStatus.PARTIALLY_PAID
        locked_inv.save(
            update_fields=["paid_amount", "due_amount", "status", "paid_date", "updated_at"]
        )

        payment = Payment.objects.create(
            institution=institution,
            student=student,
            invoice=locked_inv,
            payment_method=PaymentMethod.ADVANCE,
            amount=to_apply,
            status=PaymentStatus.SUCCESSFUL,
            transaction_id=f"ADV-{now.strftime('%Y%m%d%H%M%S')}",
            idempotency_key=f"ADV-KEY-{locked_inv.id}-{now.timestamp()}",
            payment_date=now,
            received_by=applied_by,
            notes="Paid from advance balance credit.",
        )

        _allocate_payment_to_invoice(payment, locked_inv, to_apply)

        receipt_num = get_next_receipt_number(institution, now.year)
        receipt = MoneyReceipt.objects.create(
            institution=institution,
            receipt_number=receipt_num,
            payment=payment,
            student=student,
            total_amount=to_apply,
            issued_at=now,
            issued_by=applied_by,
        )
        create_or_update_receipt_pdf(receipt)

        return payment


def initiate_online_payment(
    invoice: Invoice,
    student: Student | None = None,
    payment_method: str = "sslcommerz",
    gateway_name: str | None = None,
    return_url: str = "",
    urls: dict[str, str] | None = None,
    payer_user: User | None = None,
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Initiate an online payment session via configured gateway."""
    if invoice.due_amount <= Decimal("0.00"):
        raise ValidationError(f"Invoice {invoice.invoice_number} has zero outstanding balance.")

    stu = student or invoice.student
    gw_name = (gateway_name or payment_method or "sslcommerz").lower()
    institution = stu.institution
    adapter = get_gateway_adapter(gw_name)
    now = timezone.now()

    with transaction.atomic():
        payment = Payment.objects.create(
            institution=institution,
            student=stu,
            invoice=invoice,
            payment_method=gw_name,
            amount=invoice.due_amount,
            status=PaymentStatus.INITIATED,
            idempotency_key=idempotency_key or f"ONL-KEY-{invoice.id}-{now.timestamp()}",
            payment_date=now,
        )

        base_callback = return_url or "/api/v1/fees/payments/verify/"
        succ_url = (
            urls.get("success_url") if urls else None
        ) or f"{base_callback}?payment_id={payment.id}&status=success"
        fail_url = (
            urls.get("fail_url") if urls else None
        ) or f"{base_callback}?payment_id={payment.id}&status=fail"
        cancel_url = (
            urls.get("cancel_url") if urls else None
        ) or f"{base_callback}?payment_id={payment.id}&status=cancel"

        session_data = adapter.create_session(
            payment=payment,
            success_url=succ_url,
            fail_url=fail_url,
            cancel_url=cancel_url,
        )

        # P0 fix #3: gateway_order_id is the MERCHANT ORDER ID
        # (str(payment.id) for SSLCommerz/aamarPay; gateway paymentID for
        # bKash) — see apps/fees/gateways/base.py. The gateway session token
        # (sessionkey / paymentID) is stored separately in gateway_payload
        # and must NEVER be stored as gateway_order_id: the old code stored
        # the sessionkey there, so a genuine callback carrying
        # tran_id=<payment.id> matched nothing while a forged callback
        # carrying the sessionkey matched. Fall back to "session_id" only
        # for adapters that do not return "gateway_order_id" yet.
        # NOTE: if create_session raises (GatewayError — no mock fallback),
        # this whole atomic block rolls back, so no orphan INITIATED payment
        # row is left behind.
        gateway_order_id = session_data.get("gateway_order_id") or session_data.get(
            "session_id", ""
        )
        stored_payload = dict(session_data.get("raw_response", {}) or {})
        stored_payload["tran_id"] = str(payment.id)
        stored_payload["session_id"] = session_data.get("session_id", "")
        stored_payload["gateway_order_id"] = gateway_order_id
        payment.gateway_order_id = gateway_order_id
        payment.gateway_payload = stored_payload
        payment.status = PaymentStatus.PENDING
        payment.save(update_fields=["gateway_order_id", "gateway_payload", "status", "updated_at"])

        redir_url = session_data.get("redirect_url")
        return {
            "payment_id": str(payment.id),
            "gateway_url": redir_url,
            "redirect_url": redir_url,
            "session_id": session_data.get("session_id"),
            "amount": payment.amount,
            "currency": "BDT",
        }


def complete_online_payment(
    payment: Payment | UUID | str,
    verification_params: dict[str, Any],
) -> Payment:
    """Verify gateway response and finalize online payment atomically.

    Amount rule (P0 fix #5): settle ONLY when server validation succeeded
    AND the gateway-validated amount is present and EXACTLY equals
    ``payment.amount`` (2dp Decimal comparison). ``>=`` is deliberately
    NOT used: initiate always charges the full invoice due, so a validated
    amount larger than the stored amount is not a legitimate overpayment —
    it is a discrepancy a human must review (wrong invoice, tampered
    callback, currency confusion). A smaller validated amount is a partial
    payment, also a human decision. Both stay PENDING, flagged
    ``amount_mismatch`` + ``needs_manual_review`` in ``gateway_payload``.

    ``completed_at`` is set only here, on successful server verification /
    webhook, to ``timezone.now()``. ``payment_date`` (initiation time) is
    never overwritten.
    """
    target_id = payment.id if isinstance(payment, Payment) else payment

    # Phase 1 — load current state under a short lock, then release it
    # before calling the gateway. Holding a row lock across a network call
    # (as the old code did) blocks concurrent verify/webhook/reconcile
    # attempts on the same payment for the whole HTTP round-trip.
    with transaction.atomic():
        payment_obj = Payment.objects.select_for_update().get(id=target_id)
        if payment_obj.status == PaymentStatus.SUCCESSFUL:
            return payment_obj
        stored_amount = payment_obj.amount
        stored_payload = dict(payment_obj.gateway_payload or {})

    now = timezone.now()
    adapter = get_gateway_adapter(payment_obj.payment_method)
    # ``verify()`` must do server-to-server validation; a transport error
    # is reported by the adapter as is_valid=False (see module docstring).
    # If a future adapter raises GatewayError on transport failure instead,
    # it propagates out of here untouched and the payment stays PENDING.
    ver_result = adapter.verify(payment_obj, verification_params)
    raw_data = ver_result.get("raw_data") or {}
    val_id = _extract_val_id(verification_params, ver_result)

    if not ver_result.get("is_valid"):
        is_mismatch, mismatch_amount = _detect_amount_mismatch(ver_result)
        if is_mismatch:
            # Real money moved, wrong amount: never settle, never FAILED.
            # A human must decide (partial payment? wrong invoice?).
            logger.warning(
                "Online payment %s held for review: gateway-validated amount %s "
                "does not match initiated amount %s.",
                target_id,
                mismatch_amount,
                stored_amount,
            )
            extra = {
                "val_id": val_id,
                "amount_mismatch": True,
                "validated_amount": (str(mismatch_amount) if mismatch_amount is not None else None),
                "expected_amount": str(stored_amount),
                "needs_manual_review": True,
                "review_reason": "amount_mismatch",
            }
            merged = _merge_gateway_payload(stored_payload, raw_data, extra)
            with transaction.atomic():
                locked = Payment.objects.select_for_update().get(id=target_id)
                if locked.status == PaymentStatus.SUCCESSFUL:
                    return locked
                locked.gateway_payload = merged
                locked.save(update_fields=["gateway_payload", "updated_at"])
            raise ValidationError(
                "Gateway-validated amount does not match the initiated amount. "
                "Payment held for manual review and not settled."
            )

        # Definitive rejection OR unverifiable (gateway down / bad val_id):
        # the adapter does not distinguish them, so this layer must not
        # mark FAILED — a transient outage must not permanently fail a
        # payment the payer actually made. Stay PENDING, record the
        # failure for audit/reconciliation, and raise. Reconciliation
        # owns the FAILED transition (see apps/fees/tasks.py).
        logger.warning(
            "Online payment %s verification failed (stays PENDING): %s",
            target_id,
            ver_result.get("error_message", "verification failed"),
        )
        extra = {
            "val_id": val_id,
            "verification_failed": True,
            "verification_error": ver_result.get(
                "error_message", "Online payment verification failed with gateway."
            ),
            "failed_verification_at": now.isoformat(),
        }
        merged = _merge_gateway_payload(stored_payload, raw_data, extra)
        with transaction.atomic():
            locked = Payment.objects.select_for_update().get(id=target_id)
            if locked.status == PaymentStatus.SUCCESSFUL:
                return locked
            locked.gateway_payload = merged
            locked.save(update_fields=["gateway_payload", "updated_at"])
        raise ValidationError(
            ver_result.get("error_message", "Online payment verification failed with gateway.")
        )

    # Server validation succeeded — now the amount gate (defence in depth:
    # the adapters already reject mismatches, but the service layer must
    # never settle on adapter trust alone).
    validated_amount = _extract_validated_amount(ver_result)
    if validated_amount is None or validated_amount != stored_amount:
        logger.warning(
            "Online payment %s held for review: no gateway-validated amount "
            "or mismatch (validated=%s, expected=%s).",
            target_id,
            validated_amount,
            stored_amount,
        )
        extra = {
            "val_id": val_id,
            "amount_mismatch": validated_amount is not None,
            "amount_unverified": validated_amount is None,
            "validated_amount": (str(validated_amount) if validated_amount is not None else None),
            "expected_amount": str(stored_amount),
            "needs_manual_review": True,
            "review_reason": (
                "amount_mismatch" if validated_amount is not None else "amount_unverified"
            ),
        }
        merged = _merge_gateway_payload(stored_payload, raw_data, extra)
        with transaction.atomic():
            locked = Payment.objects.select_for_update().get(id=target_id)
            if locked.status == PaymentStatus.SUCCESSFUL:
                return locked
            locked.gateway_payload = merged
            locked.save(update_fields=["gateway_payload", "updated_at"])
        if validated_amount is None:
            raise ValidationError(
                "Gateway verification did not return a server-validated amount. "
                "Payment held for manual review and not settled."
            )
        raise ValidationError(
            "Gateway-validated amount does not match the initiated amount. "
            "Payment held for manual review and not settled."
        )

    # Phase 2 — settle, atomically, re-checking status under the lock so a
    # concurrent verify/webhook/reconcile can never settle twice.
    now = timezone.now()
    with transaction.atomic():
        payment_obj = Payment.objects.select_for_update().get(id=target_id)
        if payment_obj.status == PaymentStatus.SUCCESSFUL:
            return payment_obj

        payment_obj.status = PaymentStatus.SUCCESSFUL
        payment_obj.transaction_id = ver_result.get(
            "transaction_id", f"GW_TXN_{now.strftime('%Y%m%d%H%M%S')}"
        )
        payment_obj.gateway_payload = _merge_gateway_payload(
            stored_payload,
            raw_data,
            {"val_id": val_id, "validated_amount": str(validated_amount)},
        )
        # Gateway-confirmed completion time. payment_date (initiation time)
        # is deliberately NOT touched.
        payment_obj.completed_at = now
        payment_obj.save(
            update_fields=[
                "status",
                "transaction_id",
                "gateway_payload",
                "completed_at",
                "updated_at",
            ]
        )

        invoice = payment_obj.invoice
        if invoice:
            locked_inv = (
                Invoice.objects.select_for_update().prefetch_related("lines").get(id=invoice.id)
            )
            alloc_amt = min(payment_obj.amount, locked_inv.due_amount)
            locked_inv.paid_amount += alloc_amt
            locked_inv.due_amount = max(
                Decimal("0.00"), locked_inv.total_payable - locked_inv.paid_amount
            )
            if locked_inv.due_amount == Decimal("0.00"):
                locked_inv.status = InvoiceStatus.PAID
                locked_inv.paid_date = now.date()
            else:
                locked_inv.status = InvoiceStatus.PARTIALLY_PAID
            locked_inv.save(
                update_fields=["paid_amount", "due_amount", "status", "paid_date", "updated_at"]
            )

            _allocate_payment_to_invoice(payment_obj, locked_inv, alloc_amt)

            # Overpayment surplus (only vs the invoice's remaining due —
            # validated amount == stored amount, so this is a due that
            # shrank after initiation, e.g. a counter payment in between).
            if payment_obj.amount > alloc_amt:
                credit_student_advance(
                    student=payment_obj.student,
                    amount=payment_obj.amount - alloc_amt,
                    payment=payment_obj,
                    invoice=locked_inv,
                    description=f"Online payment surplus credit from Invoice {locked_inv.invoice_number}",
                )

        receipt_num = get_next_receipt_number(payment_obj.institution, now.year)
        receipt = MoneyReceipt.objects.create(
            institution=payment_obj.institution,
            receipt_number=receipt_num,
            payment=payment_obj,
            student=payment_obj.student,
            total_amount=payment_obj.amount,
            issued_at=now,
        )
        create_or_update_receipt_pdf(receipt)

        return payment_obj
