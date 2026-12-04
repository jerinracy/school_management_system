"""bKash payment gateway adapter (Tokenized Checkout API).

P0 hardening (Batch A, 2026-12-04 — DRAFT, sandbox only):

* Credentials come from env only (``BKASH_APP_KEY``,
  ``BKASH_APP_SECRET``, ``BKASH_USERNAME``, ``BKASH_PASSWORD``).
  The old ``mock_*`` defaults are removed; a missing credential
  raises ``GatewayConfigurationError`` at init.
* The old code sent the literal header ``Authorization: Bearer
  <redacted>`` — i.e. it never authenticated — and then fell back
  to a mock checkout URL on any failure. Both are removed: every
  call first obtains a real ``id_token`` from the token-grant
  endpoint (``POST {base}/tokenized/checkout/token/grant``) and
  sends ``Authorization: Bearer <id_token>``; any failure raises
  ``GatewayError``. No mock ``BKASH_PID_<id>`` session.
* ``verify`` is server-side ONLY, via the Payment Status API
  (``POST {base}/tokenized/checkout/payment/status`` with
  ``paymentID``). A caller-supplied ``status == "success"`` or a
  bare ``trxID`` NEVER validates on its own. Only
  ``transactionStatus == "Completed"`` (plus a ``trxID`` and an
  amount matching ``payment.amount``) from the server counts.
  If the callback says success but the queried status is not yet
  Completed, ``verify`` attempts ``execute`` once
  (``POST {base}/tokenized/checkout/execute`` — the step that
  actually deducts the money) and re-queries; a failed execute
  still ends in ``is_valid=False`` unless the re-query shows
  Completed.
* ``validate_ipn``: bKash Tokenized Checkout delivers IPNs as
  Amazon SNS HTTP notifications. This codebase has NO SNS
  signature verification (no ``SigningCertURL`` / signature
  check), so a string comparison (``transactionStatus ==
  "Completed"``) cannot authenticate an IPN. ``validate_ipn``
  therefore ALWAYS returns False (fail-closed) and logs the
  attempt. Do NOT settle a payment on an IPN alone: the webhook
  handler must call ``verify()`` (server status query) instead.
  Implementing SNS signature verification is a separate, named
  follow-up — do not fake it with a string check.

Endpoints used (bKash Tokenized Checkout v1.2.0-beta docs / official
client libraries): token grant, create, execute, payment status.
Base URLs are overridable via ``BKASH_BASE_URL``; defaults are the
documented sandbox / live tokenized roots.

``gateway_order_id``: bKash ``paymentID`` (returned by create).
``create_session`` returns it as ``"gateway_order_id"`` and the
same value as ``"session_id"`` (bKash has no separate session
token); the service layer stores ``gateway_order_id`` and passes
``paymentID`` back to ``verify``.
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

# Never log app_key / app_secret / username / password / id_token.


class BKashAdapter(PaymentGatewayAdapter):
    gateway_name = "bkash"

    def __init__(self) -> None:
        # No mock defaults: missing credentials must fail loudly.
        self.app_key = require_env("BKASH_APP_KEY", os.getenv("BKASH_APP_KEY"))
        self.app_secret = require_env(
            "BKASH_APP_SECRET", os.getenv("BKASH_APP_SECRET")
        )
        self.username = require_env("BKASH_USERNAME", os.getenv("BKASH_USERNAME"))
        self.password = require_env("BKASH_PASSWORD", os.getenv("BKASH_PASSWORD"))
        self.is_sandbox = os.getenv("BKASH_IS_SANDBOX", "true").lower() == "true"
        self.base_url = os.getenv("BKASH_BASE_URL") or (
            "https://tokenized.sandbox.bka.sh/v1.2.0-beta"
            if self.is_sandbox
            else "https://tokenized.pay.bka.sh/v1.2.0-beta"
        )
        self._id_token: str | None = None

    # -- helpers ---------------------------------------------------------

    def _grant_token(self) -> str:
        """Obtain a fresh id_token from bKash (token-grant endpoint).

        A fresh token is granted per operation for now (simple and
        safe; cache with expiry if this becomes a performance issue).
        Raises GatewayError on any failure — never a placeholder token.
        """
        url = f"{self.base_url}/tokenized/checkout/token/grant"
        try:
            resp = requests.post(
                url,
                json={"app_key": self.app_key, "app_secret": self.app_secret},
                headers={
                    "Content-Type": "application/json",
                    "username": self.username,
                    "password": self.password,
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise GatewayError(f"bKash token grant failed: {exc}") from exc
        token = data.get("id_token") if isinstance(data, dict) else None
        if not token:
            raise GatewayError(
                "bKash token grant returned no id_token "
                f"(statusCode={data.get('statusCode') if isinstance(data, dict) else None!r})."
            )
        self._id_token = token
        return token

    def _authed_headers(self, token: str) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "X-APP-Key": self.app_key,
        }

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """POST to a tokenized-checkout endpoint with a fresh id_token.

        Raises GatewayError on transport / HTTP / JSON failure.
        """
        token = self._grant_token()
        try:
            resp = requests.post(
                f"{self.base_url}{path}",
                json=payload,
                headers=self._authed_headers(token),
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise GatewayError(f"bKash API call to {path} failed: {exc}") from exc
        if not isinstance(data, dict):
            raise GatewayError(f"bKash API call to {path} returned non-JSON data.")
        return data

    def _query_status(self, payment_id: str) -> dict[str, Any]:
        return self._post(
            "/tokenized/checkout/payment/status", {"paymentID": payment_id}
        )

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
        # fail_url / cancel_url: bKash tokenized checkout takes a
        # single callbackURL; success_url is used (the callback
        # carries paymentID + status, and verify() re-checks server
        # side). Callers must route fail/cancel through the same
        # callback and let verify() decide — a browser "fail" is
        # never trusted without a server query.
        payload = {
            "mode": "0011",
            "payerReference": getattr(payment.student, "student_id", None)
            or str(payment.student_id),
            "callbackURL": success_url,
            "amount": f"{payment.amount:.2f}",
            "currency": "BDT",
            "intent": "sale",
            "merchantInvoiceNumber": str(payment.id),
        }
        data = self._post("/tokenized/checkout/create", payload)
        if data.get("statusCode") != "0000":
            raise GatewayError(
                "bKash payment creation rejected: "
                f"statusCode={data.get('statusCode')!r} "
                f"statusMessage={data.get('statusMessage')!r}"
            )
        bkash_url = data.get("bkashURL")
        payment_id = data.get("paymentID")
        if not bkash_url or not payment_id:
            raise GatewayError(
                "bKash payment creation returned no bkashURL/paymentID."
            )
        return {
            "redirect_url": bkash_url,
            "session_id": payment_id,
            # bKash paymentID is the gateway order id.
            "gateway_order_id": payment_id,
            "raw_response": data,
        }

    def verify(
        self,
        payment: Payment,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        # Caller-supplied "status"/"trxID" are NEVER trusted on their
        # own. The paymentID identifies the transaction to query.
        payment_id = (
            params.get("paymentID")
            or params.get("payment_id")
            or getattr(payment, "gateway_order_id", None)
        )
        if not payment_id:
            return self._invalid(
                params,
                "bKash verification requires paymentID (from the gateway "
                "callback, or the payment's stored gateway_order_id). "
                "A bare status/trxID cannot validate a payment.",
            )

        try:
            status_data = self._query_status(str(payment_id))
        except GatewayError as exc:
            return self._invalid(params, f"bKash status query failed: {exc}")

        # Callback claims success but the server does not (yet) show
        # Completed: attempt execute once, then re-query. Execute is
        # the step that deducts the money; it is safe to attempt when
        # the payer returned with status=success.
        if status_data.get("transactionStatus") != "Completed" and params.get(
            "status"
        ) in ("success", "Success", "SUCCESS"):
            try:
                self._post(
                    "/tokenized/checkout/execute", {"paymentID": str(payment_id)}
                )
            except GatewayError as exc:
                logger.warning("bKash execute failed for %s: %s", payment_id, exc)
            try:
                status_data = self._query_status(str(payment_id))
            except GatewayError as exc:
                return self._invalid(params, f"bKash status re-query failed: {exc}")

        if status_data.get("statusCode") != "0000":
            return self._invalid(
                params,
                "bKash status query rejected: "
                f"statusCode={status_data.get('statusCode')!r} "
                f"statusMessage={status_data.get('statusMessage')!r}",
            )
        if status_data.get("transactionStatus") != "Completed":
            return self._invalid(
                params,
                "bKash transaction is not Completed "
                f"(transactionStatus={status_data.get('transactionStatus')!r}).",
            )
        trx_id = status_data.get("trxID")
        if not trx_id:
            return self._invalid(
                params, "bKash reports Completed but returned no trxID."
            )
        validated_amount = status_data.get("amount")
        if validated_amount is not None and not amounts_equal(
            validated_amount, payment.amount
        ):
            return self._invalid(
                params,
                "Validated amount does not match the payment amount "
                f"(gateway={validated_amount!r}, expected={payment.amount}). "
                "Do not settle; mark for review.",
            )

        return {
            "is_valid": True,
            "transaction_id": trx_id,
            "validated_amount": (
                str(validated_amount) if validated_amount is not None else None
            ),
            "raw_data": status_data,
        }

    def validate_ipn(
        self,
        payload: dict[str, Any],
        headers: dict[str, Any] | None = None,
    ) -> bool:
        # FAIL-CLOSED, deliberately: bKash IPNs arrive as Amazon SNS
        # notifications and this codebase performs no SNS signature
        # verification (SigningCertURL / Signature / Message). A
        # string comparison on transactionStatus/status would let
        # anyone POST a fake "Completed" IPN. Until SNS signature
        # verification is implemented, IPNs are untrusted: return
        # False and let the verify() server-status query settle the
        # payment instead.
        logger.warning(
            "bKash IPN received but SNS signature verification is not "
            "implemented; IPN is not trusted (fail-closed). "
            "Settle via verify() server status query instead."
        )
        return False
