"""Waar ons brood te koop is (docs/features/winkelpaginas.md, "Verkooppunten").

Alleen verkooppunten die ``openbaar`` staan (na toestemming). Welke producten ze hebben volgt
uit hun bestellingen van de laatste 120 dagen: alleen hoofdproducten die zelf een zichtbare
winkelpagina hebben, zodat er nooit een verborgen of zakelijk product genoemd wordt.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

from django.db.models import F, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from customers.models_verkooppunt import Verkooppunt
from orders.models import OrderLine
from products.models import Product
from shop.services.productpagina import NietGevonden
from shop.services.winkeloverzicht import zichtbare_producten

if TYPE_CHECKING:
    from core.models import Tenant

VENSTER_DAGEN = 120
# Standaardintro van /winkel/verkooppunten/; een bakkerij zet een eigen zin in
# BrandKit.verkooppunten_intro (Instellingen > Teksten).
VERKOOP_INTRO = (
    "Ons brood vind je in de buurt: in de winkels hieronder, en op tafel in deze restaurants."
)


@dataclass
class Punt:
    verkooppunt: Verkooppunt
    producten: list[Product] = field(default_factory=list)


def _bestelde_hoofdproducten(tenant: Tenant, klant_ids: list[int]) -> dict[int, set[int]]:
    """Per klant de hoofdproduct-id's uit de bestellingen van de laatste 120 dagen (één query)."""
    sinds = timezone.now() - timedelta(days=VENSTER_DAGEN)
    rijen = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__customer_id__in=klant_ids,
            order__order_date__gte=sinds,
            product__isnull=False,
        )
        .exclude(order__status__in=["cancelled", "refunded", "failed"])
        .annotate(hoofd=Coalesce(F("product__parent_id"), F("product_id")))
        .values_list("order__customer_id", "hoofd")
        .distinct()
    )
    uit: dict[int, set[int]] = {}
    for klant, hoofd in rijen:
        uit.setdefault(klant, set()).add(hoofd)
    return uit


def verkooppunten(tenant: Tenant) -> list[Punt]:
    """Alle openbare verkooppunten met de zichtbare producten die ze hebben."""
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    punten = list(Verkooppunt.objects.for_tenant(tenant).filter(openbaar=True))
    if not punten:
        return []
    per_klant = _bestelde_hoofdproducten(tenant, [p.customer_id for p in punten])
    alle = set().union(*per_klant.values()) if per_klant else set()
    zichtbaar = {p.pk: p for p in zichtbare_producten(tenant).filter(pk__in=alle).order_by("name")}
    return [
        Punt(
            p,
            sorted(
                (zichtbaar[i] for i in per_klant.get(p.customer_id, set()) if i in zichtbaar),
                key=lambda x: x.name,
            ),
        )
        for p in punten
    ]


def verkooppunten_voor(product: Product) -> list[Verkooppunt]:
    """Openbare verkooppunten die dit product (of een variant) de laatste 120 dagen kochten.

    Eén query: de verkooppunten met een klant uit de passende bestelregels.
    """
    sinds = timezone.now() - timedelta(days=VENSTER_DAGEN)
    kopers = (
        OrderLine.objects.filter(
            order__tenant_id=product.tenant_id,
            order__order_date__gte=sinds,
        )
        .filter(Q(product_id=product.pk) | Q(product__parent_id=product.pk))
        .exclude(order__status__in=["cancelled", "refunded", "failed"])
        .values("order__customer_id")
    )
    return list(
        Verkooppunt.objects.filter(tenant_id=product.tenant_id).filter(
            openbaar=True, customer_id__in=Subquery(kopers)
        )
    )
