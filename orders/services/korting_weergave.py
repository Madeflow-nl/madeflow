"""Welke korting staat er op een order, voor de weergave (kassabon, PLAN_KASSA_ACTIECODES).

Het bedrag komt uit de regels (``OrderLine.promo_discount``), zoals bij de actiekorting op
factuur en mail (``promotions.services.readside``): de regeltotalen zijn al gekort, dit is
alleen het label erbij. Handmatige kassakorting: "Korting 10%" of "Korting"; actiecode:
"Actiekorting CODE". Geen rekenwerk, geen writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Sum

if TYPE_CHECKING:
    from orders.models import Order


@dataclass(frozen=True)
class KortingWeergave:
    label: str
    bedrag_incl: Decimal


def _procent(waarde: Decimal) -> str:
    tekst = f"{waarde.normalize():f}".replace(".", ",")
    return f"Korting {tekst}%"


def korting_op_order(order: Order, bedrag: Decimal | None = None) -> KortingWeergave | None:
    """Label en bedrag van de korting op deze order; ``None`` zonder.

    Geef ``bedrag`` mee als de regels al geladen zijn (som van ``promo_discount``): dan kost
    een order zonder korting geen enkele extra query.
    """
    # audit: geen gebruikersactie - readonly weergave
    from orders.models import ManualDiscount, OrderLine
    from promotions.models import PromoRedemption

    if bedrag is None:
        bedrag = OrderLine.objects.filter(order_id=order.pk).aggregate(som=Sum("promo_discount"))[
            "som"
        ]
    if not bedrag or bedrag <= 0:
        return None
    handmatig = ManualDiscount.objects.filter(tenant_id=order.tenant_id, order_id=order.pk).first()
    if handmatig is not None:
        label = _procent(handmatig.value) if handmatig.kind == "pct" else "Korting"
        return KortingWeergave(label=label, bedrag_incl=bedrag)
    verzilverd = (
        PromoRedemption.objects.filter(
            tenant_id=order.tenant_id, order_id=order.pk, released_at__isnull=True
        )
        .select_related("promo")
        .first()
    )
    label = f"Actiekorting {verzilverd.promo.code}" if verzilverd is not None else "Korting"
    return KortingWeergave(label=label, bedrag_incl=bedrag)
