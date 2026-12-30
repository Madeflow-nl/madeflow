"""Eerder besteld door de ingelogde klant (docs/features/winkelweergave.md).

Alleen lezen: welke producten deze klant eerder bestelde, voor het knopje
"Eerder besteld" in de kop van de winkel.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Count, Max
from django.db.models.functions import Coalesce

from orders.models import OrderLine

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer

MAX_PRODUCTEN = 6
NIET_MEETELLEN = ("cancelled", "failed")


def eerder_besteld(
    tenant: Tenant, customer: Customer, aantal: int = MAX_PRODUCTEN
) -> list[dict[str, int]]:
    """Hooguit ``aantal`` unieke hoofdproducten van deze klant, laatst besteld eerst.

    Contract: één query, gescoped op tenant én klant via de order. Per product
    ``{"id", "keer"}`` met ``keer`` = het aantal bestellingen waarin het zat. Een
    variant telt voor zijn hoofdproduct; verzendkosten, geannuleerde en mislukte
    bestellingen tellen niet. Of het nu nog te koop is, bepaalt de winkel uit
    zijn eigen catalogus.
    """
    rijen = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__customer=customer,
            product__isnull=False,
            product__is_shipping_fee=False,
        )
        .exclude(order__status__in=NIET_MEETELLEN)
        .annotate(hoofd=Coalesce("product__parent_id", "product_id"))
        .values("hoofd")
        .annotate(keer=Count("order", distinct=True), laatst=Max("order__created_at"))
        .order_by("-laatst", "hoofd")[:aantal]
    )
    return [{"id": int(r["hoofd"]), "keer": int(r["keer"])} for r in rijen]
