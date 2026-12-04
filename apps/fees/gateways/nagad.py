"""Nagad payment gateway adapter.

P0 hardening (Batch A, 2026-12-04 — DRAFT, sandbox only):

* The old adapter NEVER made a request: ``create_session`` returned
  a fabricated sandbox URL unconditionally, and ``verify`` /
  ``validate_ipn`` trusted a caller-supplied ``status`` string.
  Both are removed.
* ``create_session`` is DELIBERATELY NOT IMPLEMENTED in this draft
  and raises ``GatewayError``. A real Nagad checkout is an
  RSA-signed flow, not a plain POST:
    - merchant key pair: your private key signs requests, Nagad's
      public key encrypts the sensitive payload;
    - ``POST {base}/api/dfs/check-out/initialize/{merchantId}/{orderId}``
      with ``sensitiveData`` (AES/RSA-encrypted JSON) + ``signature``;
    - redirect the payer to the returned ``callBackUrl``;
    - ``POST {base}/api/dfs/check-out/complete/{paymentReferenceId}``
      to complete.
  The original code held NO keys and performed NO crypto, so any
  "implementation" written here without the merchant keys and the
  official Nagad merchant docs would be guesswork that looks real
  and fails (or worse, looks successful) in production. Do NOT
  re-add a fabricated URL to make Nagad "work" in the UI. Wire the
  initialize/complete flow from Nagad's official merchant
  documentation (developer.nagad.com.bd) once sandbox keys exist,
  then sandbox-test end to end before enabling the gateway.
  Required env for that work (already documented in .env.example):
  ``NAGAD_MERCHANT_ID``, ``NAGAD_MERCHANT_PRIVATE_KEY``,
  ``NAGAD_PUBLIC_KEY``, ``NAGAD_BASE_URL``.
* ``verify`` DOES make a real server call: ``GET
  {base}/api/dfs/verify/payment/{paymentRefId}`` — the verify
  endpoint corroborated by Nagad client libraries / integration
  guides (see note below). It returns ``is_valid=True`` ONLY when
  the server reports ``status == "Success"`` (and
  ``status_code == "00_0000_000"`` when present) with an
  ``issuerPaymentRefNo`` and, when the server returns an amount,
  that amount matches ``payment.amount``. No ``payment_ref_id``,
  any network error, or any non-Success status => ``is_valid=False``.
  A caller-supplied ``status``/``issuer_payment_ref`` NEVER
  validates on its own.
* ``validate_ipn`` has no payment to check an amount against and
  Nagad publishes no verifiable IPN signature for this codebase to
  check, so it delegates to the same server verify call
  (``payment_ref_id`` required) and returns False on any failure.
  There is no string-comparison path.
* Base URL: the original code used plain ``http://`` sandbox
  (``http://sandbox.mynagad.com:10080/remote-payment-gateway-1.0/api/dfs``).
  Plain HTTP is removed — ``https`` is forced for any configured
  base URL. The sandbox host itself is UNCERTAIN: sources disagree
  (``sandbox.mynagad.com:10080`` in the original code,
  ``sandboxapi.nagad.com.bd`` in newer guides). ``NAGAD_BASE_URL``
  is therefore fully overridable and defaults to the original
  host/path over https; confirm the correct sandbox host from
  Nagad merchant onboarding before testing, and record it in
  .env.example when confirmed.

VERIFY-ENDPOINT CONFIDENCE (honest note): the
``GET /api/dfs/verify/payment/{paymentRefId}`` endpoint is
corroborated by three independent secondary sources (Nagad
integration guides and the ``nagadpy`` client, which issues a GET
to exactly this path), but it was NOT confirmed against Nagad's
official docs in this batch, and one guide instead describes
verification as ``POST /check-out/complete/{merchantId}/{orderId}``.
Treat ``verify`` as UNCONFIRMED until a sandbox payment is verified
against it. If the sandbox rejects the call, ``verify`` fails closed
(``is_valid=False``) — no payment is ever settled on that basis —
and the endpoint/auth headers must be corrected from the official
docs. Do not "fix" a failing verify by trusting the callback status.

``gateway_order_id`` (once checkout is implemented): the merchant
order id, ``f"NAGAD_{payment.id}"``. The ``paymentReferenceId``
returned by initialize is a DIFFERENT id (the gateway's reference)
and must be stored separately (e.g. in ``gateway_payload``), never
as ``gateway_order_id``.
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


class NagadAdapter(PaymentGatewayAdapter):
    gateway_name = "nagad"

    def __init__(self) -> None:
        self.merchant_id = require_env(
            "NAGAD_MERCHANT_ID", os.getenv("NAGAD_MERCHANT_ID")
        )
        # Keys are required NOW, even though create_session is not yet
        # implemented, so a Nagad deployment can never start without
        # the merchant key material — and so the missing-key error
        # surfaces at startup/init, not mid-checkout. The keys are
        # NOT used by verify() (plain GET, see below); they are for
        # the initialize/complete flow to be wired later.
        self.merchant_private_key = require_env(
            "NAGAD_MERCHANT_PRIVATE_KEY",
            os.getenv("NAGAD_MERCHANT_PRIVATE_KEY"),
        )
        self.nagad_public_key = require_env(
            "NAGAD_PUBLIC_KEY", os.getenv("NAGAD_PUBLIC_KEY")
        )
        self.is_sandbox = os.getenv("NAGAD_IS_SANDBOX", "true").lower() == "true"
        configured_base = os.getenv("NAGAD_BASE_URL") or (
            "https://sandbox.mynagad.com:10080/remote-payment-gateway-1.0/api/dfs"
            if self.is_sandbox
            else "https://api.mynagad.com/api/dfs"
        )
        # Never talk to the gateway over plain http.
        if configured_base.startswith("http://"):
            raise GatewayConfigurationError(
                "NAGAD_BASE_URL must use https (plain http is not allowed "
                "for payment traffic)."
            )
        self.base_url = configured_base.rstrip("/")

    # -- helpers ---------------------------------------------------------

    def _verify_by_ref(
        self, payment_ref_id: str, expected_amount: Any = None
    ) -> dict[str, Any] | None:
        """GET the Nagad verify endpoint. Returns server data or None.

        Returns None on any transport/HTTP/JSON failure or any
        non-Success status. ``expected_amount`` (a Payment amount) is
        checked when given; pass None from ``validate_ipn`` (no
        Payment available there) — status + issuer ref are still
        required from the server in that case.
        """
        url = f"{self.base_url}/api/dfs/verify/payment/{payment_ref_id}"
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Nagad verify API call failed: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        # Server verdict only. Callback status strings are ignored.
        if str(data.get("status", "")).lower() != "success":
            return None
        status_code = data.get("status_code") or data.get("statusCode")
        if status_code is not None and str(status_code) != "00_0000_000":
            return None
        if not data.get("issuerPaymentRefNo") and not data.get(
            "issuer_payment_ref"
        ):
            return None
        amount = data.get("amount")
        if (
            expected_amount is not None
            and amount is not None
            and not amounts_equal(amount, expected_amount)
        ):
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
        # NOT IMPLEMENTED — see module docstring. Fail loudly; never
        # return a fabricated checkout URL.
        raise GatewayError(
            "Nagad checkout is not implemented in this codebase yet. "
            "It requires the RSA-signed initialize/complete flow "
            "(NAGAD_MERCHANT_PRIVATE_KEY + NAGAD_PUBLIC_KEY, POST "
            "/api/dfs/check-out/initialize/{merchantId}/{orderId}) "
            "wired from Nagad's official merchant documentation and "
            "sandbox-tested. No payment was initiated."
        )

    def verify(
        self,
        payment: Payment,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        payment_ref_id = params.get("payment_ref_id") or params.get(
            "paymentRefId"
        )
        if not payment_ref_id:
            return self._invalid(
                params,
                "Nagad verification requires payment_ref_id from the "
                "gateway callback. A bare status/issuer_payment_ref "
                "cannot validate a payment.",
            )
        data = self._verify_by_ref(str(payment_ref_id), payment.amount)
        if data is None:
            return self._invalid(
                params,
                "Nagad server verification failed: the gateway did not "
                "confirm this payment (non-Success status, amount "
                "mismatch, missing issuer reference, or verify-API "
                "failure). See adapter docstring — the verify endpoint "
                "is unconfirmed against official Nagad docs and must be "
                "sandbox-tested.",
            )
        issuer_ref = data.get("issuerPaymentRefNo") or data.get(
            "issuer_payment_ref"
        )
        return {
            "is_valid": True,
            "transaction_id": str(issuer_ref),
            "validated_amount": (
                str(data["amount"]) if data.get("amount") is not None else None
            ),
            "raw_data": data,
        }

    def validate_ipn(
        self,
        payload: dict[str, Any],
        headers: dict[str, Any] | None = None,
    ) -> bool:
        # No verifiable IPN signature exists for Nagad in this
        # codebase, so an IPN is only as good as a server verify call.
        payment_ref_id = payload.get("payment_ref_id") or payload.get(
            "paymentRefId"
        )
        if not payment_ref_id:
            return False
        return self._verify_by_ref(str(payment_ref_id)) is not None
