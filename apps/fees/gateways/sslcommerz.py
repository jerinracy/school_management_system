"""SSLCommerz payment gateway adapter for Bangladesh.

P0 hardening (Batch A, 2026-12-04 — DRAFT, sandbox only):

* Credentials come from env only (``SSLCOMMERZ_STORE_ID`` /
  ``SSLCOMMERZ_STORE_PASSWD``). The old published test defaults are removed; a missing credential raises
  ``GatewayConfigurationError`` at init instead of silently using
  test credentials.
* ``create_session`` raises ``GatewayError`` on any failure. The old
  mock fallback (``SSLCZ_MOCK_<id>`` redirect) is removed.
* ``verify`` is server-side ONLY, via the Order Validation API
  (``GET {base}/validator/api/validationserverAPI.php``) with
  ``val_id``. The old fallback that trusted a caller-supplied
  ``status`` string plus ``val_id``/``bank_tran_id`` is removed: no
  ``val_id`` (or a failed validation call) => ``is_valid=False``.
  The validated ``tran_id``, ``currency`` and ``amount`` are checked
  against ``payment``; a mismatch => ``is_valid=False``. The service
  layer must ALSO compare the returned ``validated_amount`` with
  ``payment.amount`` before settling (defence in depth).
* ``validate_ipn`` requires ``val_id`` AND a successful server
  validation via the same validation API. Per SSLCommerz's own docs
  ("After receiving the message, you must validate the message with
  Transaction Validation API of SSLCOMmerz"), server validation is
  the authoritative IPN check.
  NOTE — ``verify_sign`` / ``verify_sign_sha2`` hash check is NOT
  implemented here: its exact construction was not confirmed against
  SSLCommerz's docs in this batch. Server validation by ``val_id``
  already proves the payment; add the local hash check only as
  defence-in-depth once its algorithm is confirmed against
  SSLCommerz's official library (pysslcommerz ``hash_validate_ipn``).
  Do not invent the hash formula.

``tran_id`` / ``gateway_order_id`` scheme (see ``base.py``):
``tran_id = str(payment.id)`` and ``gateway_order_id`` stored by the
service layer MUST be that same ``tran_id``. ``create_session``
returns the gateway ``sessionkey`` separately as ``"session_id"``.
Do NOT store the sessionkey as ``gateway_order_id`` — that was the
original webhook-mismatch bug (genuine callbacks carry
``tran_id=<payment.id>``; the webhook looks up
``gateway_order_id == tran_id``). Reconciliation must use the real
``val_id`` returned by the gateway callback, never the sessionkey:
passing ``gateway_order_id`` (sessionkey) as ``val_id`` makes
validation fail and wrongly marks real payments FAILED.
Service-layer note: store ``val_id`` from the callback on the
``Payment`` (e.g. in ``gateway_payload``) at verify/webhook time so
reconciliation can re-validate with it later.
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

# Never log store_id/store_passwd or full gateway payloads containing them.


class SSLCommerzAdapter(PaymentGatewayAdapter):
    gateway_name = "sslcommerz"

    def __init__(self) -> None:
        # No defaults: missing credentials must fail loudly (sandbox only).
        self.store_id = require_env("SSLCOMMERZ_STORE_ID", os.getenv("SSLCOMMERZ_STORE_ID"))
        self.store_passwd = require_env(
            "SSLCOMMERZ_STORE_PASSWD", os.getenv("SSLCOMMERZ_STORE_PASSWD")
        )
        self.is_sandbox = os.getenv("SSLCOMMERZ_IS_SANDBOX", "true").lower() == "true"
        self.base_url = (
            "https://sandbox.sslcommerz.com"
            if self.is_sandbox
            else "https://securepay.sslcommerz.com"
        )

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _customer_details(payment: Payment) -> tuple[str, str, str]:
        """Real student/guardian contact details, or fail loudly.

        Uses only fields known on the student record (``name_en``,
        ``emergency_contact_phone``). No contact detail is invented:
        there is no real email field on the student record available
        to this adapter, so ``cus_email`` is sent empty and the
        gateway will reject the session if it requires one — record a
        real guardian email on the student/guardian record instead of
        substituting the school's billing address (the old code sent
        the school's billing email / a placeholder phone for
        every payer). A missing phone raises here: SSLCommerz requires
        ``cus_phone`` and a fabricated number would misdirect
        payment notifications.
        """
        student = payment.student
        name = getattr(student, "name_en", None) or "Student"
        phone = getattr(student, "emergency_contact_phone", None)
        if not phone:
            raise GatewayConfigurationError(
                "Cannot initiate SSLCommerz payment: no phone number on "
                f"file for student {getattr(student, 'student_id', student)} "
                "(student.emergency_contact_phone is empty). Record a real "
                "guardian phone before taking online payments."
            )
        email = getattr(student, "email", None) or ""
        return name, email, phone

    def _validate_by_val_id(self, val_id: str) -> dict[str, Any] | None:
        """Server-side validation by val_id. Returns gateway data or None.

        Returns None (never raises, never True) on network error, bad
        JSON, non-200, or a non-VALID status. The caller decides the
        verdict from the returned data.
        """
        val_url = f"{self.base_url}/validator/api/validationserverAPI.php"
        check_params = {
            "val_id": val_id,
            "store_id": self.store_id,
            "store_passwd": self.store_passwd,
            "format": "json",
        }
        try:
            resp = requests.get(val_url, params=check_params, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("SSLCommerz validation API call failed: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        if data.get("status") not in ["VALID", "VALIDATED"]:
            return None
        return data

    def _query_val_id_by_tran_id(self, tran_id: str) -> str | None:
        """Look up val_id from SSLCommerz server by merchant tran_id."""
        query_url = f"{self.base_url}/validator/api/merchantTransIDvalidationAPI.php"
        check_params = {
            "tran_id": tran_id,
            "store_id": self.store_id,
            "store_passwd": self.store_passwd,
            "format": "json",
        }
        try:
            resp = requests.get(query_url, params=check_params, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("SSLCommerz tran_id query API call failed: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        elements = data.get("element")
        if not isinstance(elements, list):
            return None
        for item in elements:
            if (
                isinstance(item, dict)
                and item.get("status") in ["VALID", "VALIDATED"]
                and str(item.get("tran_id", "")) == tran_id
                and item.get("val_id")
            ):
                return str(item["val_id"])
        return None

    def _invalid(self, params: dict[str, Any], message: str) -> dict[str, Any]:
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
        session_url = f"{self.base_url}/gwprocess/v4/api.php"

        # ONE order id: tran_id == str(payment.id) == gateway_order_id.
        tran_id = str(payment.id)
        cus_name, cus_email, cus_phone = self._customer_details(payment)

        post_data = {
            "store_id": self.store_id,
            "store_passwd": self.store_passwd,
            "total_amount": f"{payment.amount:.2f}",
            "currency": "BDT",
            "tran_id": tran_id,
            "success_url": success_url,
            "fail_url": fail_url,
            "cancel_url": cancel_url,
            "ipn_url": success_url.replace("/verify/", "/webhook/sslcommerz/"),
            "cus_name": cus_name,
            "cus_email": cus_email,
            "cus_phone": cus_phone,
            # No invented address: only the country is sent, as required
            # by the gateway; street/city are the payer's, not the school's.
            "cus_add1": "",
            "cus_city": "",
            "cus_country": "Bangladesh",
            "shipping_method": "NO",
            "product_name": "School Fees",
            "product_category": "Education",
            "product_profile": "non-physical-goods",
        }

        try:
            resp = requests.post(session_url, data=post_data, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            # No mock fallback: a failed session creation is an error.
            raise GatewayError(f"SSLCommerz session creation failed: {exc}") from exc

        if not isinstance(data, dict) or data.get("status") != "SUCCESS":
            raise GatewayError(
                "SSLCommerz session creation rejected: "
                f"{data.get('failedreason') if isinstance(data, dict) else data!r}"
            )
        sessionkey = data.get("sessionkey")
        gateway_url = data.get("GatewayPageURL")
        if not sessionkey or not gateway_url:
            raise GatewayError(
                "SSLCommerz session creation returned SUCCESS without " "sessionkey/GatewayPageURL."
            )

        return {
            "redirect_url": gateway_url,
            # Gateway session token — NOT the order id.
            "session_id": sessionkey,
            # Merchant order id the service layer stores as gateway_order_id.
            "gateway_order_id": tran_id,
            "raw_response": data,
        }

    def verify(
        self,
        payment: Payment,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        # Caller-supplied "status" is NEVER trusted. Only val_id +
        # a server validation call can prove this payment.
        val_id = params.get("val_id")
        if not val_id:
            val_id = self._query_val_id_by_tran_id(str(payment.id))
        if not val_id:
            return self._invalid(
                params,
                "SSLCommerz verification requires val_id from the gateway "
                "callback. No val_id was supplied — the payment cannot be "
                "validated (do not pass sessionkey/gateway_order_id as val_id).",
            )

        data = self._validate_by_val_id(str(val_id))
        if data is None:
            return self._invalid(
                params,
                "SSLCommerz server validation failed or returned a "
                "non-VALID status for the supplied val_id.",
            )

        # Cross-check the validated transaction against THIS payment.
        if str(data.get("tran_id", "")) != str(payment.id):
            return self._invalid(
                params,
                "Validated tran_id does not match this payment "
                f"(gateway tran_id={data.get('tran_id')!r}, "
                f"payment id={payment.id}).",
            )
        if data.get("currency") not in (None, "BDT"):
            return self._invalid(
                params,
                f"Validated currency {data.get('currency')!r} is not BDT.",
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
            "transaction_id": data.get("bank_tran_id") or str(val_id),
            "validated_amount": str(validated_amount),
            "raw_data": data,
        }

    def validate_ipn(
        self,
        payload: dict[str, Any],
        headers: dict[str, Any] | None = None,
    ) -> bool:
        # IPN is a server-to-server POST anyone can forge, so the
        # payload's own "status" proves nothing. Require val_id AND a
        # successful server validation (see _validate_by_val_id).
        # NOTE: verify_sign/verify_sign_sha2 local hash check is not
        # implemented — see module docstring. Server validation is the
        # authoritative check per SSLCommerz's docs.
        val_id = payload.get("val_id")
        if not val_id:
            return False
        data = self._validate_by_val_id(str(val_id))
        if data is None:
            return False
        # The validated transaction must carry a tran_id (the merchant
        # order id); without it the IPN cannot be tied to a payment.
        return bool(data.get("tran_id"))
