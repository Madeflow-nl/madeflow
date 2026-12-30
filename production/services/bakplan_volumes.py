"""Broodaantallen per productiedag, voor het bakplan van de energie-server.

Zelfde telling als de productielijst (``PRODUCTION_OVERVIEW_STATUSES``), beperkt tot één
categorie (bij een variant die van de ouder), zonder split-ouders, verzendkosten en uitgesloten
producten, plus de voorraadproductie. Gebruikt door ``manage.py bakplan_volumes``, de forced
command van de bakplan-sleutel. Zie docs/features/bakplan-volumes.md.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from django.db.models import Exists, OuterRef, Q, Sum
from django.utils import timezone

from core.constants import PRODUCTION_OVERVIEW_STATUSES
from core.models import Tenant
from orders.models import OrderLine
from production.models import StockProduction
from products.models import ProductCategory


def _in_categorie(tenant: Tenant, slug: str, product_pad: str) -> Exists:
    """Product (of bij een variant de ouder) zit in categorie ``slug`` van ``tenant``."""
    eigen = ProductCategory.objects.filter(tenant=tenant, slug=slug, products=OuterRef(product_pad))
    return Exists(eigen)


def _product_filter(tenant: Tenant, slug: str, pad: str) -> Q:
    zonder_ouder = Q(**{f"{pad}__parent__isnull": True}) & _in_categorie(tenant, slug, pad)
    met_ouder = Q(**{f"{pad}__parent__isnull": False}) & _in_categorie(
        tenant, slug, f"{pad}__parent"
    )
    return (zonder_ouder | met_ouder) & Q(
        **{f"{pad}__is_shipping_fee": False, f"{pad}__exclude_from_production": False}
    )


def bakplan_volumes(tenant: Tenant, categorie_slug: str, dagen: int) -> list[tuple[date, int]]:
    """Gesommeerde aantallen per productiedag, van vandaag tot en met ``dagen - 1`` dagen vooruit."""
    vandaag = timezone.localdate()
    tot = vandaag + timedelta(days=dagen)
    totaal: Counter[date] = Counter()

    regels = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__status__in=PRODUCTION_OVERVIEW_STATUSES,
            order__is_split_parent=False,
            order__production_date__gte=vandaag,
            order__production_date__lt=tot,
        )
        .filter(_product_filter(tenant, categorie_slug, "product"))
        .values("order__production_date")
        .annotate(n=Sum("quantity"))
    )
    for rij in regels:
        totaal[rij["order__production_date"]] += int(rij["n"] or 0)

    voorraad = (
        StockProduction.objects.filter(
            tenant=tenant, production_date__gte=vandaag, production_date__lt=tot
        )
        .filter(_product_filter(tenant, categorie_slug, "product"))
        .values("production_date")
        .annotate(n=Sum("quantity"))
    )
    for rij in voorraad:
        totaal[rij["production_date"]] += int(rij["n"] or 0)

    return sorted((d, n) for d, n in totaal.items() if n)
