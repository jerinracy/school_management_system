"""Celery background tasks for billing, fine accrual, and payment reconciliation.

P0 hardening (Batch A, 2026-12-04 — DRAFT): see
``reconcile_pending_payments_task`` — the old code passed
``gateway_order_id`` (the gateway sessionkey, NOT a ``val_id``) as
``val_id`` to the validation API, so server validation always failed and
every genuinely-paid pending payment was marked FAILED after 60 minutes.
"""
import logging
from datetime import timedelta
from typing import Any

from celery import shared_task
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.academics.models import ClassLevel
from apps.fees.gateways import get_gateway_adapter
from apps.fees.models import Payment, PaymentStatus
from apps.fees.services.fine_service import evaluate_overdue_invoices_batch
from apps.fees.services.invoice_service import generate_bulk_invoices
from apps.fees.services.payment_service import complete_online_payment
from apps.institutions.models import AcademicSession, Institution

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def generate_bulk_invoices_task(
    self: Any,
    institution_id: str,
    session_id: str,
    class_level_id: str,
    section_id: str | None = None,
    billing_month: int | None = None,
    billing_year: int = 2026,
    invoice_type: str = "monthly",
    as_issued: bool = True,
) -> dict[str, Any]:
    """Background task to generate bulk invoices for an entire class/section."""
    try:
        institution = Institution.objects.get(id=institution_id)
        session = AcademicSession.objects.get(id=session_id)
        class_level = ClassLevel.objects.get(id=class_level_id)

        res = generate_bulk_invoices(
            institution=institution,
            session=session,
            class_level=class_level,
            section_id=section_id,
            billing_month=billing_month,
            billing_year=billing_year,
            invoice_type=invoice_type,
            as_issued=as_issued,
        )
        return res
    except Exception as exc:
        raise self.retry(exc=exc) from exc


@shared_task(bind=True, max_retries=3, default_retry_delay=120)
def calculate_overdue_fines_task(self: Any, institution_id: str) -> dict[str, Any]:
    """Background cron task to evaluate late fines on overdue invoices."""
    try:
        count = evaluate_overdue_invoices_batch(institution_id=institution_id)
        return {"institution_id": institution_id, "updated_invoices": count}
    except Exception as exc:
        raise self.retry(exc=exc) from exc


@shared_task(bind=True, max_retries=3, default_retry_delay=120)
def reconcile_pending_payments_task(
    self: Any,
    institution_id: str | None = None,
    older_than_minutes: int = 15,
) -> dict[str, Any]:
    """Background task to query gateway status or expire stale pending payments.

    P0 fix #4 — the ``val_id`` rule (analysis §8.4):

    * Reconciliation re-validates with the REAL ``val_id`` the gateway
      returned for the payment, stored in ``gateway_payload["val_id"]``
      at verify/webhook time (see ``complete_online_payment``). It NEVER
      passes ``gateway_order_id`` as ``val_id``: for SSLCommerz that value
      is the sessionkey (or, under the new scheme, the merchant order id),
      never a ``val_id`` — the validation API answers INVALID for it.
    * A payment with NO stored ``val_id``, or whose stored ``val_id`` IS
      the sessionkey / ``gateway_order_id`` (i.e. validation was never done
      correctly), is NEVER marked FAILED and is NEVER "verified" with the
      sessionkey. It stays PENDING, is flagged ``needs_manual_review`` in
      ``gateway_payload`` for a human to chase, and counts as
      ``needs_review``. This is the exact bug that failed real payments
      after 60 minutes.
    * A payment is marked FAILED only when server validation was ACTUALLY
      attempted with a real ``val_id`` and the adapter returned a
      definitive failure (``is_valid=False``, no exception), AND the
      payment is older than 60 minutes. A gateway/network error (adapter
      raised) never fails a payment — it stays PENDING for the next run.
    * An amount mismatch / unverified amount reported by
      ``complete_online_payment`` (``ValidationError``) is a review hold,
      never a failure: the payment stays PENDING, flagged by the service
      layer, and counts as ``needs_review``.

    ``processed`` is captured BEFORE the loop: the old code called
    ``qs.count()`` after mutating statuses, which re-ran the
    status-filtered query and under-counted. Payment ids are materialised
    up front so status changes during the loop cannot skip rows.
    """
    try:
        cutoff = timezone.now() - timedelta(minutes=older_than_minutes)
        qs = Payment.objects.filter(
            status__in=[PaymentStatus.INITIATED, PaymentStatus.PENDING],
            created_at__lte=cutoff,
        )
        if institution_id:
            qs = qs.filter(institution_id=institution_id)

        payment_ids = list(qs.values_list("id", flat=True))
        total = len(payment_ids)

        reconciled_count = 0
        failed_count = 0
        review_count = 0
        error_count = 0
        fail_cutoff = timezone.now() - timedelta(minutes=60)

        for payment_id in payment_ids:
            try:
                payment = Payment.objects.get(id=payment_id)
            except Payment.DoesNotExist:
                continue
            payload = dict(payment.gateway_payload or {})
            session_token = payment.gateway_order_id or ""
            val_id = payload.get("val_id") or ""

            # No real val_id, or the stored "val_id" is just the session
            # token / order id: validation was never done correctly.
            # Never verify with it, never fail the payment.
            if not val_id or val_id == session_token:
                payload["needs_manual_review"] = True
                payload["review_reason"] = (
                    "missing_val_id" if not val_id else "val_id_is_session_token"
                )
                payment.gateway_payload = payload
                payment.save(update_fields=["gateway_payload", "updated_at"])
                logger.warning(
                    "Reconcile: payment %s has no real val_id (stored=%r); "
                    "leaving PENDING for manual review, never FAILED.",
                    payment.id,
                    val_id,
                )
                review_count += 1
                continue

            try:
                adapter = get_gateway_adapter(payment.payment_method)
                # tran_id is the merchant order id (str(payment.id)) — the
                # value the gateway was given at session creation. The
                # session token appears nowhere in these params.
                ver_params = {
                    "val_id": val_id,
                    "tran_id": str(payment.id),
                    "payment_id": str(payment.id),
                    "mer_txnid": payload.get("mer_txnid") or payload.get("order_id") or str(payment.id),
                    "transaction_id": payment.transaction_id or str(payment.id),
                }
                ver_result = adapter.verify(payment, ver_params)
            except Exception as exc:
                # Gateway/network error: NOT a definitive failure. Leave
                # PENDING for the next run; never fail on an error.
                logger.warning(
                    "Reconcile: gateway verify raised for payment %s; "
                    "leaving PENDING: %s",
                    payment.id,
                    exc,
                )
                error_count += 1
                continue

            if ver_result.get("is_valid"):
                try:
                    complete_online_payment(payment, ver_params)
                except ValidationError as exc:
                    # Amount mismatch / unverified amount: the service
                    # layer already flagged it for manual review. Review
                    # hold, never a failure.
                    logger.warning(
                        "Reconcile: payment %s passed gateway validation "
                        "but was held for review by complete_online_payment: %s",
                        payment.id,
                        exc,
                    )
                    review_count += 1
                    continue
                reconciled_count += 1
            elif payment.created_at <= fail_cutoff:
                # Definitive server failure (adapter returned, did not
                # raise) with a real val_id, on a payment older than 60
                # minutes: only now is FAILED correct.
                payment.status = PaymentStatus.FAILED
                payment.save(update_fields=["status", "updated_at"])
                failed_count += 1
            # Else: definitive failure but younger than 60 minutes — give
            # the payer / gateway time; leave PENDING for the next run.

        return {
            "processed": total,
            "reconciled": reconciled_count,
            "failed": failed_count,
            "needs_review": review_count,
            "errors": error_count,
        }
    except Exception as exc:
        raise self.retry(exc=exc) from exc
