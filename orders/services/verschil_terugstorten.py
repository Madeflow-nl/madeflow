"""Verschil terugstorten na het verlagen van een betaalde bestelling.

Waarheids-contract:
- ``terug_te_storten(order)`` = alles wat betaald is, min alle terugbetalingen die
  niet mislukt of geannuleerd zijn (gelukt, lopend, contant), min het ordertotaal.
  Nooit negatief. Server-leidend: de UI rekent dit nooit zelf.
- Alleen Mollie-betalingen (online, met ``tr_``-id, geen pinterminal) kunnen via
  Mollie terug. Pin, contant, overschrijving en bitcoin maakt de bakker zelf over.
- ``stort_verschil_terug`` stort precies dat bedrag terug, verdeeld over de
  Mollie-betalingen (nieuwste eerst) als het niet in één past (besluit productowner
  2026-11-22). Het bedrag dat de bakker zag moet gelijk zijn aan de herberekening;
  vóór elk deel wordt opnieuw gerekend, zodat een dubbele klik of een tweede
  tabblad nooit meer terugstort dan het verschil (fail-closed, ADR-0002 regel 2).
- De bestelling zelf verandert niet: geen status, geen ``refunded_at`` (dat volgt
  pas als alles terug is, ``confirm_order_refunded``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from core.constants import GIFT_VOUCHER_METHOD
from orders.models import Order
from orders.services.audit import log_verschil_terugstorten
from payments.models import Payment, Refund

if TYPE_CHECKING:
    from django.contrib.auth.models import User

#: ``Refund.metadata["soort"]`` voor een terugstorting van het verschil.
SOORT_VERSCHIL = "verschil"

_POS_METHOD = "pointofsale"
_NIET_GEREKEND = (Refund.STATUS_FAILED, Refund.STATUS_CANCELED)


class VerschilError(ValueError):
    """Terugstorten kan niet; de boodschap is geschikt voor de bakker."""


class VerschilGewijzigdError(VerschilError):
    """Het bedrag in beeld klopt niet meer met de server (dubbel klik, tweede tab)."""


@dataclass(frozen=True)
class VerschilResultaat:
    """Wat er is gestart, en wat (nog) niet."""

    bedrag: Decimal
    refunds: list[Refund] = field(default_factory=list)
    mislukt: Decimal = Decimal("0")
    fout: str = ""


def _gereserveerd(payment: Payment) -> Decimal:
    return sum(
        (r.amount for r in payment.refunds.all() if r.status not in _NIET_GEREKEND),
        Decimal("0"),
    )


def _betaald(order: Order) -> list[Payment]:
    return [p for p in order.payments.all() if p.status == "paid"]


def terug_te_storten(order: Order) -> Decimal:
    """Te veel betaald bedrag dat nog niet terug is of onderweg is, als geld.

    Een bondeel (methode ``cadeaubon``) gaat nooit als geld terug: de bon telt eerst mee voor
    het ordertotaal, en wat terug kan is hooguit wat met geld betaald is.
    """
    betalingen = _betaald(order)
    geld = sum(
        (p.amount - _gereserveerd(p) for p in betalingen if p.method != GIFT_VOUCHER_METHOD),
        Decimal("0"),
    )
    bon = sum(
        (p.amount - _gereserveerd(p) for p in betalingen if p.method == GIFT_VOUCHER_METHOD),
        Decimal("0"),
    )
    teveel = geld + bon - (order.total or Decimal("0"))
    return max(Decimal("0"), min(geld, teveel))


def _mollie_betalingen(order: Order) -> list[Payment]:
    """Mollie-betalingen met ruimte, nieuwste eerst."""
    kandidaten = [
        p for p in _betaald(order) if p.mollie_payment_id and (p.method or "") != _POS_METHOD
    ]
    return sorted(kandidaten, key=lambda p: p.pk, reverse=True)


def _ruimte(payment: Payment) -> Decimal:
    if any(r.status not in Refund.TERMINAL_STATUSES for r in payment.refunds.all()):
        return Decimal("0")  # er loopt al een refund; Mollie-pad wacht daarop
    return max(Decimal("0"), payment.amount - _gereserveerd(payment))


def _verdeling(order: Order, bedrag: Decimal) -> list[tuple[Payment, Decimal]]:
    rest = bedrag
    delen: list[tuple[Payment, Decimal]] = []
    for payment in _mollie_betalingen(order):
        if rest <= 0:
            break
        deel = min(rest, _ruimte(payment))
        if deel > 0:
            delen.append((payment, deel))
            rest -= deel
    if rest > 0:
        return []
    return delen


def kan_via_mollie(order: Order) -> bool:
    """Past het hele verschil op de Mollie-betalingen en mag deze bakkerij refunden?"""
    bedrag = terug_te_storten(order)
    if bedrag <= 0:
        return False  # gewone bestelling: geen tenant-query op orderdetail
    tenant = order.tenant
    if tenant.is_demo or not tenant.mollie_api_key:
        return False
    return bool(_verdeling(order, bedrag))


def _vers(order: Order) -> Order:
    vers: Order = (
        Order.objects.for_tenant(order.tenant)
        .prefetch_related("payments__refunds")
        .get(pk=order.pk)
    )
    return vers


def stort_verschil_terug(
    order: Order, bedrag: Decimal, *, door: User | None = None
) -> VerschilResultaat:
    """Stort het te veel betaalde verschil terug via Mollie.

    ``bedrag`` is wat de bakker in beeld had; wijkt het af van de herberekening,
    dan ``VerschilGewijzigdError`` zonder Mollie-call. Mislukt het eerste deel, dan
    ``VerschilError``; mislukt een later deel, dan blijven de gestarte delen staan
    en meldt het resultaat het mislukte deel.
    """
    from payments.refund_service import RefundService
    from payments.services import RefundNotAllowedError

    actueel = _vers(order)
    verschil = terug_te_storten(actueel)
    if verschil <= 0:
        raise VerschilGewijzigdError("Er is niets meer terug te storten.")
    if bedrag != verschil:
        raise VerschilGewijzigdError(
            "Het bedrag is intussen veranderd. Ververs de pagina en probeer het opnieuw."
        )
    delen = _verdeling(actueel, verschil)
    if not delen:
        raise VerschilError(
            "Dit bedrag kan niet via Mollie terug (andere betaalwijze, of er loopt al een "
            "terugstorting). Maak het zelf over naar de klant."
        )
    try:
        service = RefundService(actueel.tenant)
    except (RefundNotAllowedError, ValueError) as exc:
        raise VerschilError(str(exc)) from exc

    gestart: list[Refund] = []
    nog = verschil
    fout = ""
    for payment, deel in delen:
        if nog > terug_te_storten(_vers(actueel)):
            fout = "Het bedrag is intussen veranderd; niet alles is teruggestort."
            break
        try:
            refund = service.initiate(
                payment,
                f"Terugbetaling verschil bestelling {actueel.order_number}",
                amount=deel,
                extra_metadata={"soort": SOORT_VERSCHIL},
            )
        except Exception as exc:  # noqa: BLE001 - elke providerfout = dit deel mislukt
            fout = str(exc)[:200] or exc.__class__.__name__
            break
        gestart.append(refund)
        nog -= deel

    log_verschil_terugstorten(
        actueel,
        bedrag=verschil,
        refunds=[{"payment_id": r.payment_id, "bedrag": str(r.amount)} for r in gestart],
        mislukt=nog,
        actor_user=door,
    )
    if not gestart:
        raise VerschilError(f"Terugstorten via Mollie is mislukt: {fout}")
    return VerschilResultaat(bedrag=verschil, refunds=gestart, mislukt=nog, fout=fout)


def verschil_context(order: Order) -> dict[str, Any]:
    """Velden voor het opslaan-antwoord en de betaalkaart."""
    bedrag = terug_te_storten(order)
    return {
        "terug_te_storten": bedrag,
        "kan_via_mollie": kan_via_mollie(order),
        "teruggestort": order.verschil_teruggegeven,
    }
