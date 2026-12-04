"""Abstract Base Class for Bangladeshi Payment Gateway Adapters.

P0 hardening contract (Batch A, 2026-12-04 — DRAFT, sandbox only):

* Server-side verification only. ``verify()`` must confirm a payment by
  calling the gateway's own server API with credentials held on this
  server. It must NEVER return ``is_valid=True`` on the strength of a
  caller-supplied status string (``status``, ``pay_status``,
  ``transactionStatus``, ``trxID`` on its own, ...). If server
  validation cannot be done — no ``val_id`` / transaction id, network
  error, unexpected response — return ``is_valid=False`` with a clear
  ``error_message``. Never ``True``.
* ``validate_ipn()`` must do signature and/or server validation, never
  a string comparison. Where a gateway publishes no verifiable IPN
  signature, ``validate_ipn()`` must call the server verification API
  (``verify()``) and return ``False`` on any failure. See each adapter
  for what is / is not verifiable for that gateway.
* No mock fallbacks. On gateway failure an adapter raises
  :class:`GatewayError` (``create_session``) or returns
  ``is_valid=False`` (``verify``). It never returns a fabricated
  redirect URL, session key, or success payload.
* No secrets in code. All credentials come from environment variables;
  a missing required credential raises :class:`GatewayConfigurationError`
  at adapter init, loudly, instead of silently using a test default.

``tran_id`` / ``gateway_order_id`` scheme (ONE scheme, all gateways):

* The merchant order id for a payment is ``str(payment.id)`` — the
  ``Payment`` row created by ``initiate_online_payment`` before the
  gateway is called. The gateway's ``tran_id`` / ``merchantInvoiceNumber``
  / ``request_id`` is that value, and the service layer must store that
  SAME value in ``Payment.gateway_order_id``.
* ``create_session()`` returns BOTH keys, separately:
  ``"gateway_order_id"`` — the merchant order id above (what the
  service layer stores, and what webhooks / reconciliation look up by);
  ``"session_id"`` — the gateway's own session token (SSLCommerz
  ``sessionkey``, bKash ``paymentID``, ...). The session token is NEVER
  the order id and must NEVER be stored in ``gateway_order_id``.
  (The original bug: SSLCommerz stored the ``sessionkey`` as
  ``gateway_order_id`` while sending ``tran_id=str(payment.id)``, so a
  genuine callback carrying ``tran_id=<payment.id>`` matched nothing
  and a forged callback carrying the sessionkey matched.)
* ``verify()`` additionally returns ``"validated_amount"`` (the amount
  the gateway itself reports, as a string) when server validation
  succeeds, so the service layer can compare it with
  ``payment.amount`` before settling. Amount mismatch = do not settle.

Public method signatures (``create_session``, ``verify``,
``validate_ipn``, ``gateway_name``) are unchanged from the original
adapters so ``payment_service.py`` callers keep working. The only
contract change is the extra ``"gateway_order_id"`` /
``"validated_amount"`` keys in returned dicts, and that
``create_session`` now raises instead of returning a mock session.
"""

from abc import ABC, abstractmethod
from decimal import Decimal, InvalidOperation
from typing import Any

from apps.fees.models import Payment


class GatewayError(Exception):
    """Gateway call failed (network, bad response, rejected session).

    Raised by ``create_session`` instead of returning a mock/fallback
    session. Callers should surface this as a failed initiation, never
    as a successful payment.
    """


class GatewayConfigurationError(GatewayError):
    """A required gateway credential / setting is missing.

    Raised at adapter init (fail loudly, sandbox only) so a
    misconfigured gateway can never silently fall back to test
    credentials or a mock flow.
    """


def require_env(name: str, value: str | None) -> str:
    """Return an env value or raise if it is missing/blank.

    No default credentials are ever supplied here — see module docstring.
    """
    if value is None or not str(value).strip():
        raise GatewayConfigurationError(
            f"{name} is not set. Set it in the environment (see .env.example; "
            "sandbox credentials only — never commit real keys)."
        )
    return str(value).strip()


def amounts_equal(validated: Any, expected: Any) -> bool:
    """Compare two money amounts as Decimals to 2 places.

    Returns False (never raises) when either side is missing or
    unparsable, so a malformed gateway amount can never validate.
    """
    try:
        if validated is None or expected is None:
            return False
        return Decimal(str(validated)).quantize(Decimal("0.01")) == Decimal(
            str(expected)
        ).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, AttributeError):
        return False


class PaymentGatewayAdapter(ABC):
    """Unified interface for online payment gateways (SSLCommerz, bKash, Nagad, aamarPay)."""

    gateway_name: str

    @abstractmethod
    def create_session(
        self,
        payment: Payment,
        success_url: str,
        fail_url: str,
        cancel_url: str,
    ) -> dict[str, Any]:
        """Initiate payment session with the gateway and return session ID & redirect URL.

        Returns:
            dict containing at least:
                - "redirect_url": URL to send the payer's browser to.
                - "session_id": gateway session token (NOT the order id).
                - "gateway_order_id": merchant order id (= str(payment.id)
                  for SSLCommerz/aamarPay; gateway paymentID for bKash;
                  order id for Nagad). The service layer stores THIS in
                  Payment.gateway_order_id.
                - "raw_response": raw gateway response.

        Raises:
            GatewayError / GatewayConfigurationError on any failure.
            Never returns a mock/fallback session.
        """
        raise NotImplementedError

    @abstractmethod
    def verify(
        self,
        payment: Payment,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Perform server-to-server transaction verification against the gateway.

        ``params`` (callback / webhook payload) is treated as an
        UNTRUSTED claim: it may supply ids (``val_id``, ``paymentID``,
        ``tran_id``, ...) used to query the gateway, but the verdict
        comes only from the gateway server's response.

        Returns:
            dict containing:
                - "is_valid": bool indicating payment authenticity.
                - "transaction_id": gateway confirmation ID/TrxID.
                - "validated_amount": amount the gateway reports (str),
                  when validation succeeded; else absent.
                - "raw_data": raw payload returned by the gateway.
                - "error_message": optional failure message.
        """
        raise NotImplementedError

    @abstractmethod
    def validate_ipn(
        self,
        payload: dict[str, Any],
        headers: dict[str, Any] | None = None,
    ) -> bool:
        """Validate Instant Payment Notification (IPN) / webhook signature.

        Must do signature and/or server validation. A payload whose
        status string merely says "success" is NOT valid. Returns False
        on any doubt. See each adapter for the gateway-specific method
        and for any gateway where true signature validation is
        impossible (fail-closed, documented there).
        """
        raise NotImplementedError

    def validate_ipn_signature(
        self,
        payload: dict[str, Any],
        headers: dict[str, Any] | None = None,
    ) -> bool:
        """Alias for validate_ipn."""
        return self.validate_ipn(payload, headers)
