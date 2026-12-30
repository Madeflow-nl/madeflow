"""Route-keuze voor terugstorten van een creditfactuur: Mollie of handmatig.

Mollie alleen bij een betaalde factuur via de betaalpagina, een webshop-order of
een betaallink; al het andere (onbetaald, overschrijving, contant, incasso,
bitcoin, toonbank) maakt de bakker zelf over. Fail-closed: elke twijfel is
handmatig. Zie ``docs/features/creditfactuur-terugstorten.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.db.models import Sum
from django.utils.dateparse import parse_datetime

from core.logging import get_logger
from orders.models import Invoice
from orders.services.factuur_orders import factuur_orders
from payments.models import Payment, Refund

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

# Waarom handmatig: letterlijk wat de bakker in de modal en op het detail leest.
REASON_UNPAID = "De factuur is nog niet betaald."
REASON_DIRECT_DEBIT = "De factuur is per incasso betaald; een incasso kan nog worden teruggeboekt."
REASON_BITCOIN = "De factuur is met bitcoin betaald."
REASON_COUNTER = "De factuur is aan de toonbank betaald."
REASON_NOT_MOLLIE = "De factuur is niet via Mollie betaald."
REASON_NO_KEY = "Er is geen Mollie-koppeling ingesteld."
REASON_NOT_FOUND = "De Mollie-betaling van deze factuur is niet gevonden."
REASON_REMAINDER = "Er kan via Mollie niet meer terug dan er van de betaling over is."


@dataclass(frozen=True)
class CreditRefundRoute:
    """Hoe het geld van een creditfactuur terug naar de klant gaat.

    ``is_mollie``: automatisch via een Mollie-refund; anders maakt de bakker het
    zelf over en staat in ``reason`` waarom. ``payment`` is alleen gevuld na
    ``resolve_credit_refund_route`` (de betaling waarop teruggestort wordt).
    """

    is_mollie: bool
    reason: str = ""
    payment: Payment | None = None


def manual_route(reason: str) -> CreditRefundRoute:
    """Handmatige route met de reden als NL-zin."""
    return CreditRefundRoute(is_mollie=False, reason=reason)


def _mollie_key_available(tenant: Tenant) -> bool:
    return bool(tenant.mollie_api_key) and not tenant.is_demo


def _refund_room(payment: Payment) -> Decimal:
    """Wat er van een betaling nog terug kan: bedrag min alle niet-mislukte refunds."""
    reserved = payment.refunds.exclude(
        status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED]
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return max(Decimal("0"), payment.amount - reserved)


def earlier_refunded_amount(original: Invoice) -> Decimal:
    """Wat er op de betaling(en) van deze factuur al terug is buiten creditfacturen om.

    Kassa, annulering of het Mollie-dashboard (voor zover MadeFlow het kent). Alleen
    ter informatie in het formulier: de bakker ziet het vóór hij de creditfactuur
    maakt en beslist zelf. Leest alleen.
    """
    _reason, payments = _classify(original)
    if not payments:
        return Decimal("0")
    return Refund.objects.filter(payment__in=payments, credit_note__isnull=True).exclude(
        status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED]
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")


def _paid_payments(original: Invoice) -> list[Payment]:
    """Betaalde betalingen van de factuur zelf en van de gefactureerde orders."""
    own = list(original.payments.filter(status="paid"))
    via_orders = list(Payment.objects.filter(order__in=factuur_orders(original), status="paid"))
    return own + via_orders


def _manual_reason_for(payment: Payment) -> str:
    """Reden waarom deze betaling niet automatisch terug kan, of "" als het wel kan."""
    if payment.direct_debit_mandate_id is not None or payment.method == "directdebit":
        return REASON_DIRECT_DEBIT
    if payment.btcpay_invoice_id or payment.method == "bitcoin":
        return REASON_BITCOIN
    if payment.method == "pointofsale":
        return REASON_COUNTER
    if not payment.mollie_payment_id:
        return REASON_NOT_MOLLIE
    return ""


def _classify(original: Invoice) -> tuple[str, list[Payment]]:
    """Reden voor handmatig (of "") plus de Mollie-betalingen die in aanmerking komen.

    Eén incasso-, bitcoin- of toonbankbetaling maakt de hele route handmatig:
    bij een gemengde factuur is niet te zeggen welk deel waarvandaan kwam.
    """
    if not original.is_paid:
        return REASON_UNPAID, []
    payments = _paid_payments(original)
    for payment in payments:
        reason = _manual_reason_for(payment)
        if reason and reason != REASON_NOT_MOLLIE:
            return reason, []
    return "", [p for p in payments if not _manual_reason_for(p)]


def preview_credit_refund_route(original: Invoice, amount: Decimal) -> CreditRefundRoute:
    """Verwachte route voor de modal, zonder netwerk en zonder iets op te slaan.

    Contract: zegt ``is_mollie`` alleen als de factuur betaald is via een
    Mollie-betaling met genoeg ruimte, of via een betaallink (dan optimistisch:
    het ``tr_``-id wordt pas bij aanmaken opgehaald; lukt dat niet, dan wordt het
    alsnog handmatig). Incasso, bitcoin, toonbank en onbetaald zijn altijd handmatig.
    """
    reason, payments = _classify(original)
    if reason:
        return manual_route(reason)
    if not _mollie_key_available(original.tenant):
        return manual_route(REASON_NO_KEY)
    if payments:
        if any(_refund_room(p) >= amount for p in payments):
            return CreditRefundRoute(is_mollie=True)
        return manual_route(REASON_REMAINDER)
    if original.mollie_payment_link_id:
        return CreditRefundRoute(is_mollie=True)
    return manual_route(REASON_NOT_MOLLIE)


def resolve_credit_refund_route(original: Invoice, amount: Decimal) -> CreditRefundRoute:
    """Definitieve route bij het aanmaken van een creditfactuur.

    Contract: ``is_mollie`` met ``payment`` als er een Mollie-betaling is met
    minstens ``amount`` ruimte. Bij een betaallink zonder ``Payment``-rij wordt het
    ``tr_``-id bij Mollie opgehaald en als ``Payment`` (factuur, paid) vastgelegd;
    idempotent op ``mollie_payment_id``. Fail-closed: elke twijfel (geen sleutel,
    Mollie-fout, betaling van een andere factuur, te weinig ruimte) = handmatig.
    """
    reason, payments = _classify(original)
    if reason:
        return manual_route(reason)
    if not _mollie_key_available(original.tenant):
        return manual_route(REASON_NO_KEY)
    if not payments and original.mollie_payment_link_id:
        link_payment = _payment_for_link(original)
        if link_payment is None:
            return manual_route(REASON_NOT_FOUND)
        payments = [link_payment]
    if not payments:
        return manual_route(REASON_NOT_MOLLIE)
    for payment in payments:
        if _refund_room(payment) >= amount:
            return CreditRefundRoute(is_mollie=True, payment=payment)
    return manual_route(REASON_REMAINDER)


def _fetch_payment_link_payments(original: Invoice) -> list[dict[str, Any]]:
    """Betalingen van de Mollie-betaallink van deze factuur (rauwe API-call)."""
    from mollie.api.client import Client as MollieClient

    client = MollieClient()
    client.set_api_key(original.tenant.mollie_api_key)
    resp = client.perform_http_call(
        "GET", f"payment-links/{original.mollie_payment_link_id}/payments"
    )
    payments: list[dict[str, Any]] = (resp.json().get("_embedded") or {}).get("payments", [])
    return payments


def _payment_for_link(original: Invoice) -> Payment | None:
    """Leg de betaalde betaallink-betaling vast als ``Payment``, of ``None`` (fail-closed)."""
    try:
        link_payments = _fetch_payment_link_payments(original)
    except Exception:
        logger.warning("credit_refund_payment_link_lookup_failed", invoice_id=original.pk)
        return None
    paid = next((p for p in link_payments if p.get("status") == "paid" and p.get("id")), None)
    if paid is None:
        return None
    try:
        amount_data = paid.get("amount") or {}
        if amount_data.get("currency") != "EUR":
            return None
        amount = Decimal(str(amount_data.get("value")))
    except (InvalidOperation, TypeError):
        return None
    existing = Payment.objects.filter(mollie_payment_id=str(paid["id"])).first()
    if existing is not None:
        # Idempotent; een betaling van een ander doel is nooit van deze factuur.
        return existing if existing.invoice_id == original.pk else None
    # audit: geen gebruikersactie - spiegel van een al betaalde Mollie-betaling
    return Payment.objects.create(
        invoice=original,
        amount=amount,
        status="paid",
        mollie_payment_id=str(paid["id"]),
        method=str(paid.get("method") or ""),
        paid_at=parse_datetime(str(paid.get("paidAt") or "")) or original.paid_at,
    )
