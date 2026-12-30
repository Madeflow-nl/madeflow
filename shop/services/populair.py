"""Populaire producten van een webshop (docs/features/winkelweergave.md).

Eén bron voor "Vaak gekozen" in de lege lade, de suggesties bij zoeken zonder
resultaat en de 404-pagina: meest besteld in de laatste 30 dagen.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.db.models import Count
from django.db.models.functions import Coalesce
from django.utils import timezone

from orders.models import OrderLine

if TYPE_CHECKING:
    from core.models import Tenant

DAGEN = 30


def populaire_product_ids(tenant: Tenant, aantal: int = 8, dagen: int = DAGEN) -> list[int]:
    """Ids van de meest bestelde hoofdproducten, populairste eerst.

    Contract: één query, tenant-gescoped via de order. Een variant telt voor zijn
    hoofdproduct; verzendkosten tellen niet. Bij gelijke stand het laagste id
    (vaste volgorde). Of het product nog te koop is, bepaalt de aanroeper (de
    winkel kiest uit zijn eigen catalogus, de 404 filtert zelf).
    """
    sinds = timezone.now() - timedelta(days=dagen)
    rijen = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__created_at__gte=sinds,
            product__isnull=False,
            product__is_shipping_fee=False,
        )
        .annotate(hoofd=Coalesce("product__parent_id", "product_id"))
        .values("hoofd")
        .annotate(n=Count("id"))
        .order_by("-n", "hoofd")[:aantal]
    )
    return [int(r["hoofd"]) for r in rijen]
