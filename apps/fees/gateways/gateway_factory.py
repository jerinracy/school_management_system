"""Payment Gateway factory for resolving provider adapters.

P0 change (Batch A): an unknown gateway name used to silently default
to SSLCommerz, which could send a payment to the wrong gateway and
still look successful. It now raises ``ValueError`` listing the known
gateways, so a bad ``payment_method`` fails loudly at initiation
instead of mis-routing money. ``"card"`` is still accepted as an
alias for SSLCommerz (the web/Flutter clients historically send it);
that alias is kept deliberately and should be removed once clients
send ``"sslcommerz"`` explicitly.
"""

from apps.fees.gateways.aamarpay import AamarPayAdapter
from apps.fees.gateways.base import PaymentGatewayAdapter
from apps.fees.gateways.bkash import BKashAdapter
from apps.fees.gateways.nagad import NagadAdapter
from apps.fees.gateways.sslcommerz import SSLCommerzAdapter

_GATEWAY_REGISTRY: dict[str, type[PaymentGatewayAdapter]] = {
    "sslcommerz": SSLCommerzAdapter,
    "card": SSLCommerzAdapter,
    "bkash": BKashAdapter,
    "nagad": NagadAdapter,
    "aamarpay": AamarPayAdapter,
}


def get_gateway_adapter(gateway_name: str) -> PaymentGatewayAdapter:
    """Return an adapter instance for the specified gateway or payment method.

    Raises:
        ValueError: if ``gateway_name`` is empty or unknown. Previously
            this silently returned an SSLCommerz adapter; see module
            docstring.
        GatewayConfigurationError: if the adapter's required env
            credentials are missing (raised by the adapter's __init__).
    """
    key = (gateway_name or "").lower().strip()
    adapter_cls = _GATEWAY_REGISTRY.get(key)
    if not adapter_cls:
        known = ", ".join(sorted(set(_GATEWAY_REGISTRY)))
        raise ValueError(
            f"Unknown payment gateway: {gateway_name!r}. "
            f"Known gateways: {known}."
        )
    return adapter_cls()
