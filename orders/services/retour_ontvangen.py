"""Bakker ontvangt een retour (docs/features/retour.md, Ontvangen en voorraad).

Per regel: wat er echt binnen is en of het terug in de verkoop gaat. Fail-closed onder
een row-lock: alleen een retour met een label (``label_verstuurd`` of ``onderweg``),
aantallen hooguit wat is aangemeld. Idempotent: een tweede keer ontvangen doet niets,
dus de voorraad komt maar één keer terug. Geen orderstatus-wijziging, geen
``StockCorrection``; de voorraad leest de regels zelf (``production.services.stock_retour``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import Order, Retour, RetourStatus
from orders.services.retour_aanmelden import RetourGeweigerd

if TYPE_CHECKING:
    from core.models import Tenant

ONTVANGBAAR = (RetourStatus.LABEL_VERSTUURD, RetourStatus.ONDERWEG)
AL_ONTVANGEN = (RetourStatus.ONTVANGEN, RetourStatus.TERUGBETAALD)


def ontvang_retour(
    retour: Retour, regels: Sequence[tuple[int, int, bool]], actor: Any, request: Any = None
) -> Retour:
    """Zet de retour op ``ontvangen``; ``regels`` = (retourregel-id, ontvangen, terug in verkoop)."""
    with transaction.atomic():
        retour = Retour.objects.for_tenant(retour.tenant).select_for_update().get(pk=retour.pk)
        if retour.status in AL_ONTVANGEN:
            return retour
        if retour.status not in ONTVANGBAAR:
            raise RetourGeweigerd(
                "Deze retour heeft nog geen label, dus er kan nog niets binnen zijn."
            )
        bestaand = {regel.pk: regel for regel in retour.regels.all()}
        if {regel_id for regel_id, _n, _t in regels} != set(bestaand):
            raise RetourGeweigerd("Vul voor elke regel van de retour in wat er binnen is.")
        for regel_id, ontvangen, terug in regels:
            regel = bestaand[regel_id]
            if ontvangen < 0 or ontvangen > regel.aantal:
                raise RetourGeweigerd("Er kan niet meer binnen zijn dan de klant heeft aangemeld.")
            regel.ontvangen_aantal = ontvangen
            regel.terug_in_verkoop = terug and ontvangen > 0
            regel.save(update_fields=["ontvangen_aantal", "terug_in_verkoop"])
        retour.status = RetourStatus.ONTVANGEN
        retour.ontvangen_op = timezone.now()
        retour.save(update_fields=["status", "ontvangen_op"])
        log_activity(
            tenant=retour.tenant,
            actor=actor,
            action="webshop_retour_ontvangen",
            target_type="order",
            target_id=retour.order_id,
            target_label=retour.order.order_number or "",
            changes={
                "retour_id": retour.pk,
                "terug_in_verkoop": sum(n for _id, n, t in regels if t),
            },
            request=request,
        )
    return retour


def retouren_bij_order(tenant: Tenant, order: Order) -> list[Retour]:
    """Lopende en afgeronde retouren van deze order, met regels en product (voor de kaart)."""
    # audit: geen gebruikersactie - readonly weergave voor de bakker
    return list(
        Retour.objects.for_tenant(tenant)
        .filter(order=order)
        .exclude(status=RetourStatus.GEANNULEERD)
        .select_related("zending", "creditfactuur")
        .prefetch_related("regels__orderregel__product")
        .order_by("aangemeld_op")
    )
