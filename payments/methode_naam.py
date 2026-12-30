"""De betaalwijze van een Mollie-betaling zoals Mollie hem meldt (iDEAL, Creditcard, ...).

``Payment.method`` krijgt de echte methode bij de paid-webhook. Is die nog niet binnen of
onbekend (leeg of "mollie"), dan heet het "Online betaling".
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, pgettext

if TYPE_CHECKING:
    from orders.models import Order

# Merknamen blijven; alleen gewone woorden worden vertaald.
_MERKEN = {
    "ideal": "iDEAL",
    "bancontact": "Bancontact",
    "applepay": "Apple Pay",
    "googlepay": "Google Pay",
    "paypal": "PayPal",
    "sofort": "SOFORT",
    "eps": "EPS",
    "giropay": "Giropay",
    "belfius": "Belfius",
    "kbc": "KBC",
}


def mollie_methode_naam(method: str | None) -> str:
    """Leesbare naam van een Mollie-methode; onbekend of nog niet binnen: "Online betaling"."""
    methode = (method or "").strip().lower()
    if methode in _MERKEN:
        return _MERKEN[methode]
    if methode == "creditcard":
        return pgettext("betaalwijze op bedankpagina", "Creditcard")
    if methode and methode != "mollie":
        return methode.capitalize()
    return gettext("Online betaling")


def _is_mollie_online(method: str) -> bool:
    """Niet de kassa-instrumenten (contant, pin, Mollie-terminal, bitcoin, cadeaubon, incasso)."""
    from core.constants import COUNTER_PAYMENT_METHODS, GIFT_VOUCHER_METHOD
    from payments.services_btcpay import BITCOIN_METHOD
    from payments.services_direct_debit_intent import DIRECT_DEBIT_METHOD
    from payments.services_terminal import POS_METHOD

    return method not in (
        *COUNTER_PAYMENT_METHODS,
        GIFT_VOUCHER_METHOD,
        BITCOIN_METHOD,
        DIRECT_DEBIT_METHOD,
        POS_METHOD,
        "ccv",
    )


def online_methode_van(payments: Any) -> str:
    """De methode van de laatst betaalde online betaling in ``payments``, of "" als er geen is."""
    online = [p for p in payments if p.status == "paid" and _is_mollie_online(p.method or "")]
    if not online:
        return ""
    online.sort(key=lambda p: (p.paid_at or p.created_at, p.pk))
    return str(online[-1].method or "")


def online_betaalnaam(order: Order) -> str:
    """Naam van de online betaling van een kassa-order; geen betaalde betaling: "Online betaling"."""
    return mollie_methode_naam(online_methode_van(order.payments.all()))
