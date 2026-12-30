"""De bakker verwerkt een herroeping (docs/features/herroeping.md, Wat de bakker ziet).

Hele bestelling vóór verzending: één klik annuleert en betaalt terug via de bestaande
``OrderCancelService``. Een deel (besluit 9a): geen automatische annulering; de
kaart zegt wat eruit moet en welk bedrag terug, de bakker doet het met de bestaande
middelen en zet de herroeping op verwerkt. Daarna is de verzendblokkade weg.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import Herroeping
from pricing.utils import quantize_for_display
from pricing.vat import share_of

if TYPE_CHECKING:
    from core.models import Tenant

ACTIE_ANNULEREN = "annuleren_en_terugbetalen"
ACTIE_VERWERKT = "verwerkt"
ANNULEER_REDEN = "Herroeping door de klant (bedenktijd)"


class VerwerkenGeweigerd(ValueError):
    """Verwerken geweigerd; de tekst is een hele zin voor de bakker."""


def geld_binnen(order: Any) -> bool:
    """Is er voor deze bestelling al betaald (online, aan de balie of via een betaalde factuur)?"""
    if order.is_paid:
        return True
    factuur = getattr(order, "invoice", None)
    return bool(factuur is not None and factuur.is_paid)


def kan_annuleren(herroeping: Herroeping) -> bool:
    """Eén klik mag alleen bij een hele bestelling die nog niet verzonden is."""
    return (
        herroeping.hele_bestelling
        and herroeping.voor_verzending
        and herroeping.order.status == "processing"
    )


def terug_te_betalen(herroeping: Herroeping) -> list[dict[str, Any]]:
    """Per herroepen regel: naam, aantal en het bedrag dat terug moet, incl. btw.

    Met een regeltotaal-momentopname: de hele regel is exact dat totaal, een deel naar rato
    (koude blik 17 nov: totaal / aantal x aantal maakte van 13,60 13,59). Oudere regels: aantal x
    stukprijs incl. btw (``unit_price`` is exclusief; koude blik 8 okt).
    """
    # audit: geen gebruikersactie - readonly weergave voor de kaart
    return [
        {"naam": regel_naam(regel), "aantal": regel.aantal, "bedrag": _bedrag(regel)}
        for regel in herroeping.regels.select_related("orderregel__product").order_by("pk")
    ]


def _bedrag(regel: Any) -> Decimal:
    if regel.regeltotaal_incl is not None and regel.besteld_aantal:
        return share_of(Decimal(regel.regeltotaal_incl), regel.aantal, regel.besteld_aantal)
    return quantize_for_display(_stukprijs(regel) * regel.aantal)


def regel_naam(regel: Any) -> str:
    """Naam uit de momentopname; oude regels zonder momentopname via de orderregel."""
    if regel.product_naam:
        return str(regel.product_naam)
    product = regel.orderregel.product if regel.orderregel else None
    return product.name if product else "product"


def _stukprijs(regel: Any) -> Decimal:
    if regel.stukprijs_incl is not None:
        return Decimal(regel.stukprijs_incl)
    if regel.orderregel is None or not regel.orderregel.quantity:
        return Decimal("0")
    stuk: Decimal = Decimal(regel.orderregel.line_total_incl_vat) / regel.orderregel.quantity
    return stuk


def verwerk_herroeping(
    tenant: Tenant, herroeping: Herroeping, *, actie: str, actor: Any, request: Any = None
) -> dict[str, Any]:
    """Verwerk ``herroeping``: annuleren en terugbetalen, of alleen op verwerkt zetten.

    Contract: fail-closed op tenant en op de actie (annuleren alleen als ``kan_annuleren``);
    al verwerkt = niets doen (idempotent, ``{"al_verwerkt": True}``). Annuleren gebruikt
    ``OrderCancelService.cancel`` met refund als er een Mollie-betaling is; anders annuleert
    hij zonder refund en zegt de uitkomst dat de bakker zelf terugbetaalt.
    """
    if herroeping.tenant_id != tenant.pk:
        raise VerwerkenGeweigerd("Deze herroeping hoort niet bij jouw bakkerij.")
    with transaction.atomic():
        vers = Herroeping.objects.for_tenant(tenant).select_for_update().get(pk=herroeping.pk)
        if vers.verwerkt_op is not None:
            return {"al_verwerkt": True}
        uitkomst: dict[str, Any] = {"al_verwerkt": False, "geannuleerd": False}
        if actie == ACTIE_ANNULEREN:
            uitkomst.update(_annuleer(vers, actor))
        elif actie != ACTIE_VERWERKT:
            raise VerwerkenGeweigerd("Onbekende actie.")
        vers.verwerkt_op = timezone.now()
        vers.verwerkt_door = actor if getattr(actor, "is_authenticated", False) else None
        vers.save(update_fields=["verwerkt_op", "verwerkt_door"])
        if uitkomst.get("geannuleerd"):
            # De hele bestelling is geannuleerd: eerdere open herroepingen van dezelfde order
            # zijn daarmee ook verwerkt (anders toont de kaart nog een terugbetaal-instructie).
            Herroeping.objects.for_tenant(tenant).filter(
                order_id=vers.order_id, verwerkt_op__isnull=True
            ).update(verwerkt_op=vers.verwerkt_op, verwerkt_door=vers.verwerkt_door)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="herroeping_verwerkt",
            target_type="order",
            target_id=vers.order_id,
            target_label=vers.order.order_number or "",
            changes={"herroeping_id": vers.pk, "actie": actie, **uitkomst},
            request=request,
        )
    return uitkomst


def _annuleer(herroeping: Herroeping, actor: Any) -> dict[str, Any]:
    from orders.services.order_cancel import OrderCancelService

    if not kan_annuleren(herroeping):
        raise VerwerkenGeweigerd(
            "Alleen een hele bestelling die nog niet verzonden is kun je hier annuleren."
        )
    service = OrderCancelService()
    # Dezelfde poort als het vangnet in cancel(): zonder Mollie-betaling geen refund-poging.
    refund = service._has_refundable_payment(herroeping.order)
    resultaat = service.cancel(herroeping.order, actor=actor, reason=ANNULEER_REDEN, refund=refund)
    return {
        "geannuleerd": True,
        "geld_binnen": geld_binnen(herroeping.order),
        "refund": refund,
        "refund_error": resultaat.get("refund_error"),
    }
