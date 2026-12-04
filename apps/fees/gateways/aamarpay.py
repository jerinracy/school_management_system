"""aamarPay payment gateway adapter.

P0 hardening (Batch A, 2026-12-04 — DRAFT, sandbox only):

* The hardcoded signature key formerly in ``aamarpay.py``
  is REMOVED from source. ``AAMARPAY_STORE_ID`` and
  ``AAMARPAY_SIGNATURE_KEY`` come from env only; a missing
  credential raises ``GatewayConfigurationError`` at init.
* ``create_session`` raises ``GatewayError`` on any failure. The old
  fallback that returned a fabricated ``{base}/pay?tran_id=...``
  URL with a fake ``result: true`` payload is removed.
* ``verify`` is server-side ONLY, via aamarPay's Search Transaction
  API (official docs):
  ``GET {base}/api/v1/trxcheck/request.php?request_id={tran_id}
  &store_id=...&signature_key=...&type=json``.
  Only ``status_code == "2"`` (successful transaction) AND
  ``pay_status == "Successful"``, with ``mer_txnid`` equal to our
  ``tran_id`` and the returned ``amount`` equal to
  ``payment.amount``, counts as valid. A caller-supplied
  ``pay_status`` or ``opt_a == "success"`` NEVER validates on its
  own. No ``tran_id`` / failed lookup / network error =>
  ``is_valid=False``.
  NOTE: aamarPay's own API sends ``signature_key`` as a URL query
  parameter; that is their documented design, not this code's
  choice. Keep all aamarPay traffic on https and never log the
  full request URL (it contains the key).
* ``validate_ipn``: true signature validation is IMPOSSIBLE for
  aamarPay — the "signature key" is a static credential sent as-is,
  not a signing key; nothing in the IPN/success POST is signed or
  hashed (aamarPay's own docs/guides state this). So
  ``validate_ipn`` does the only trustworthy thing: it calls the
  Search Transaction API server-side for the ``mer_txnid`` in the
  payload and returns True only on ``status_code == "2"`` +
  ``pay_status == "Successful"``. Any failure => False.

``tran_id`` / ``gateway_order_id`` scheme (see ``base.py``):
``tran_id = str(payment.id)`` (max 32 chars per aamarPay docs).
``create_session`` returns ``"gateway_order_id"`` = that tran_id.
aamarPay returns no separate session token for the JSON initiate
flow, so ``"session_id"`` is also the tran_id here — documented
deliberately, not a confusion of the two concepts.
"""

import logging
import os
from typing import Any

import requests

from apps.fees.gateways.base import (
    GatewayConfigurationError,
    GatewayError,
    PaymentGatewayAdapter,
    amounts_equal,
    require_env,
)
from apps.fees.models import Payment

logger = logging.getLogger(__name__)

# Never log signature_key or a full trxcheck URL (it embeds the key).


class AamarPayAdapter(PaymentGatewayAdapter):
    gateway_name = "aamarpay"

    def __init__(self) -> None:
        # No defaults and no hardcoded key: missing credentials fail loudly.
        self.store_id = require_env(
            "AAMARPAY_STORE_ID", os.getenv("AAMARPAY_STORE_ID")
        )
        self.signature_key = require_env(
            "AAMARPAY_SIGNATURE_KEY", os.getenv("AAMARPAY_SIGNATURE_KEY")
        )
        self.is_sandbox = os.getenv("AAMARPAY_IS_SANDBOX", "true").lower() == "true"
        self.base_url = os.getenv("AAMARPAY_BASE_URL") or (
            "https://sandbox.aamarpay.com"
            if self.is_sandbox
            else "https://secure.aamarpay.com"
        )

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _customer_details(payment: Payment) -> tuple[str, str, str]:
        """Real student contact details, or fail loudly.

        Uses only fields known on the student record (``name_en``,
        ``emergency_contact_phone``). No contact detail is invented:
        there is no real email field on the student record available
        to this adapter, so ``cus_email`` is sent empty and the
        gateway will reject the session if it requires one — record a
        real guardian email instead of substituting the school's
        billing address (the old code sent the school's billing
        email and a placeholder phone number for every payer). A missing phone raises
        here: aamarPay requires ``cus_phone`` and a fabricated number
        would misdirect payment notifications.
        """
        student = payment.student
        name = getattr(student, "name_en", None) or "Student"
        phone = getattr(student, "emergency_contact_phone", None)
        if not phone:
            raise GatewayConfigurationError(
                "Cannot initiate aamarPay payment: no phone number on "
                f"file for student {getattr(student, 'student_id', student)} "
                "(student.emergency_contact_phone is empty). Record a real "
                "guardian phone before taking online payments."
            )
        email = getattr(student, "email", None) or ""
        return name, email, phone

    def _search_transaction(self, tran_id: str) -> dict[str, Any] | None:
        """Search Transaction API lookup. Returns server data or None.

        Returns None on transport/HTTP/JSON failure. The caller
        applies the verdict (status_code / pay_status / amount).
        The request URL is never logged (it contains signature_key).
        """
        url = f"{self.base_url}/api/v1/trxcheck/request.php"
        params = {
            "request_id": tran_id,
            "store_id": self.store_id,
            "signature_key": self.signature_key,
            "type": "json",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("aamarPay Search Transaction call failed: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        return data

    def _invalid(
        self, params: dict[str, Any], message: str
    ) -> dict[str, Any]:
        return {
            "is_valid": False,
            "transaction_id": "",
            "raw_data": params,
            "error_message": message,
        }

    # -- PaymentGatewayAdapter ------------------------------------------

    def create_session(
        self,
        payment: Payment,
        success_url: str,
        fail_url: str,
        cancel_url: str,
    ) -> dict[str, Any]:
        endpoint = f"{self.base_url}/jsonpost.php"
        tran_id = str(payment.id)
        cus_name, cus_email, cus_phone = self._customer_details(payment)

        post_data = {
            "store_id": self.store_id,
            "signature_key": self.signature_key,
            "tran_id": tran_id,
            "amount": f"{payment.amount:.2f}",
            "currency": "BDT",
            "desc": "School Fees",
            "cus_name": cus_name,
            "cus_email": cus_email,
            "cus_phone": cus_phone,
            "success_url": success_url,
            "fail_url": fail_url,
            "cancel_url": cancel_url,
            "type": "json",
        }

        try:
            resp = requests.post(endpoint, json=post_data, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            # No mock fallback: a failed session creation is an error.
            raise GatewayError(
                f"aamarPay session creation failed: {exc}"
            ) from exc

        if not isinstance(data, dict) or data.get("result") != "true":
            raise GatewayError(
                "aamarPay session creation rejected: "
                f"{data if isinstance(data, dict) else data!r}"
            )
        payment_url = data.get("payment_url")
        if not payment_url:
            raise GatewayError(
                "aamarPay session creation returned result=true without "
                "payment_url."
            )

        return {
            "redirect_url": payment_url,
            # aamarPay JSON initiate returns no separate session token;
            # session_id == tran_id here, by design (see docstring).
            "session_id": tran_id,
            # Merchant order id the service layer stores as gateway_order_id.
            "gateway_order_id": tran_id,
            "raw_response": data,
        }

    def verify(
        self,
        payment: Payment,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        # Caller-supplied "pay_status"/"opt_a" are NEVER trusted.
        # The tran_id identifies the transaction to look up server-side.
        tran_id = (
            params.get("mer_txnid")
            or params.get("tran_id")
            or params.get("request_id")
            or getattr(payment, "gateway_order_id", None)
            or str(payment.id)
        )
        data = self._search_transaction(str(tran_id))
        if data is None:
            return self._invalid(
                params,
                "aamarPay server verification failed (Search Transaction "
                "API error or unexpected response).",
            )
        if str(data.get("status_code", "")) != "2":
            return self._invalid(
                params,
                "aamarPay transaction is not successful "
                f"(status_code={data.get('status_code')!r}, "
                f"status_title={data.get('status_title')!r}).",
            )
        if str(data.get("pay_status", "")).lower() != "successful":
            return self._invalid(
                params,
                f"aamarPay pay_status is {data.get('pay_status')!r}, "
                "not Successful.",
            )
        if str(data.get("mer_txnid", "")) != str(tran_id):
            return self._invalid(
                params,
                "aamarPay mer_txnid does not match the requested tran_id.",
            )
        validated_amount = data.get("amount")
        if not amounts_equal(validated_amount, payment.amount):
            return self._invalid(
                params,
                "Validated amount does not match the payment amount "
                f"(gateway={validated_amount!r}, expected={payment.amount}). "
                "Do not settle; mark for review.",
            )
        return {
            "is_valid": True,
            "transaction_id": data.get("pg_txnid") or str(tran_id),
            "validated_amount": str(validated_amount),
            "raw_data": data,
        }

    def validate_ipn(
        self,
        payload: dict[str, Any],
        headers: dict[str, Any] | None = None,
    ) -> bool:
        # True signature validation is IMPOSSIBLE for aamarPay: the
        # "signature key" is a static credential, not a signing key,
        # and nothing in the callback is signed/hashed. So the IPN
        # is verified server-side via Search Transaction instead.
        tran_id = payload.get("mer_txnid") or payload.get("tran_id")
        if not tran_id:
            return False
        data = self._search_transaction(str(tran_id))
        if data is None:
            return False
        return (
            str(data.get("status_code", "")) == "2"
            and str(data.get("pay_status", "")).lower() == "successful"
            and str(data.get("mer_txnid", "")) == str(tran_id)
        )
