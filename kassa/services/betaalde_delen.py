"""Wat er op een lopende rekening al betaald is, per betaling, voor het scherm (splitsen)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.constants import GIFT_VOUCHER_METHOD

if TYPE_CHECKING:
    from orders.models import Order
    from payments.models import Payment

CONTANT, PIN, QR, BITCOIN, CADEAUBON = "contant", "pin", "qr", "bitcoin", "cadeaubon"


def _soort(payment: Payment) -> str:
    """De betaalweg zoals de kassier hem kent; een Mollie-methode heet intern "qr"."""
    from payments.services_btcpay import BITCOIN_METHOD
    from payments.services_terminal import POS_METHOD

    if payment.method == CONTANT:
        return CONTANT
    if payment.method in (PIN, POS_METHOD):
        return PIN
    if payment.method == GIFT_VOUCHER_METHOD:
        return CADEAUBON
    return BITCOIN if payment.method == BITCOIN_METHOD else QR


def betaalde_delen(order: Order | None) -> list[dict[str, str]]:
    """De betaalde betalingen, oudste eerst, als ``{"soort", "bedrag", "naam"}``.

    ``naam`` is bij een online (Mollie) betaling de methode zoals Mollie hem meldt
    (iDEAL, Creditcard, ... of "Online betaling" zolang hij onbekend is), anders leeg.

    Leest ``order.payments.all()`` zodat de prefetch van ``list_tables`` geldt: geen
    extra query per tafel.
    """
    if order is None:
        return []
    betaald = [p for p in order.payments.all() if p.status == "paid"]
    betaald.sort(key=lambda p: (p.created_at, p.pk))
    from payments.methode_naam import mollie_methode_naam

    return [
        {
            "soort": soort,
            "bedrag": str(p.amount),
            "naam": mollie_methode_naam(p.method) if soort == QR else "",
        }
        for p in betaald
        for soort in (_soort(p),)
    ]
