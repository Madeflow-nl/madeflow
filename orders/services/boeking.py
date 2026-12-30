"""Regels voor boekingen (workshop): altijd los, en altijd vooraf betaald.

Zie docs/features/boeking-product.md. Elke regel is gedeeld door de buitendeur
(``OrderCreateSerializer``) en het fail-closed vangnet in ``place_webshop_order``
(ADR-0002 regel 2). Beide besluiten zijn van 23 sep 2026.
"""

from __future__ import annotations

from datetime import date

from core.models import Tenant
from products.models import Product
from products.services.availability import get_bulk_availability

# Query-budget: hooguit zoveel kandidaat-dagen gaan langs de cap-motor (5 queries per
# dag). Dekt alle zondagen in het afrekenvenster; voorbij de grens geen "vol" vooraf,
# maar ``create_order`` weigert een volle dag nog steeds.
VOLLE_DAGEN_MAX = 20

BOEKING_BETAALWIJZEN = frozenset({"mollie", "bitcoin"})
BOEKING_VOORAF_MELDING = "Een workshop betaal je vooraf: online of met Bitcoin."

BOEKING_LOS_MELDING = (
    "Een workshop boek je los. Rond eerst je andere bestelling af of leeg je mandje."
)


def boeking_mengfout(tenant: Tenant, product_ids: list[int]) -> str | None:
    """Geef de melding terug als een boeking met iets anders in één bestelling zit.

    Contract: ``product_ids`` is één id per orderregel. Bij twee of meer regels
    waarvan er minstens één een boeking is (eigen vlag of via de parent) volgt
    ``BOEKING_LOS_MELDING``, anders ``None``. Ook twee boekingen samen, of dezelfde
    boeking op twee regels, is mengen. Tenant-scoped: een product van een andere
    tenant telt niet mee (dat weigert ``create_order`` op eigen grond).
    """
    if len(product_ids) < 2:
        return None
    products = (
        Product.objects.for_tenant(tenant).select_related("parent").filter(pk__in=set(product_ids))
    )
    if any(p.boeking_effectief for p in products):
        return BOEKING_LOS_MELDING
    return None


def boeking_betaalfout(tenant: Tenant, product_ids: list[int], payment_method: str) -> str | None:
    """Geef de melding terug als een boeking niet vooraf betaald wordt.

    Contract: zit er een boeking in de bestelling (eigen vlag of via de parent), dan
    mag de betaalwijze alleen ``BOEKING_BETAALWIJZEN`` zijn (Mollie of Bitcoin).
    Afrekenen bij afhalen en op rekening worden geweigerd met
    ``BOEKING_VOORAF_MELDING``. Zonder boeking ``None``. Tenant-scoped.
    """
    if payment_method in BOEKING_BETAALWIJZEN or not product_ids:
        return None
    products = (
        Product.objects.for_tenant(tenant).select_related("parent").filter(pk__in=set(product_ids))
    )
    if any(p.boeking_effectief for p in products):
        return BOEKING_VOORAF_MELDING
    return None


def volle_boekingsdagen(products: list[Product], dates: list[date], tenant: Tenant) -> set[date]:
    """Geef de datums terug waarop een boeking uit het mandje al volgeboekt is.

    Contract: per datum vraagt dit de cap-motor (``get_bulk_availability``), dezelfde
    bron als de catalogus-badge en de muur bij het plaatsen. Een datum is vol zodra
    één mandje-product daar ``is_sold_out`` is. Een product zonder cap op enige laag
    maakt nooit een dag vol. Geen sessie-sleutel: een boeking houdt geen deeg vast.
    Tenant-scoped: alleen orders van ``tenant`` tellen. Weergave vooraf, geen muur;
    ``create_order`` blijft weigeren. Kost een vast aantal queries per datum; alleen
    de eerste ``VOLLE_DAGEN_MAX`` datums (op volgorde) worden getoetst, zodat een
    boeking die elke dag kan het publieke endpoint niet 90 keer de motor laat vragen.
    """
    if not products or not dates:
        return set()
    product_ids = [p.pk for p in products]
    volle: set[date] = set()
    for dag in sorted(dates)[:VOLLE_DAGEN_MAX]:
        info_map = get_bulk_availability(product_ids, dag, tenant)
        if any(info is not None and info.is_sold_out for info in info_map.values()):
            volle.add(dag)
    return volle
