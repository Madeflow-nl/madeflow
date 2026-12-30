"""De openbare stand "Vandaag nog te koop in de bakkerij".

Wat een klant mag zien, en niets meer: per brood het product-id, de naam, de kleine
foto, het vrije aantal en de gastprijs, plus hoe laat de winkel sluit en hoe de
bakkerij te bereiken is. Staat reserveer direct aan, dan komt er een
``reserveer_url`` bij en vallen WhatsApp en telefoon weg.
Geen gereserveerde aantallen, geen omzet, geen klant- of ordergegevens.

De stand is alleen zichtbaar als de bakkerij dat aanzette
(``Tenant.vandaag_te_koop_publiek``), de winkel nu open is en er iets vrij ligt.
In elk ander geval is het antwoord alleen ``{"zichtbaar": false}``: de site
toont dan niets, zonder te verraden waarom. Zie ``docs/features/winkelpot.md``.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.utils import timezone

from announcements.services import blocked_dates_for
from branding.models import BrandKit
from orders.services.available_dates import get_available_dates
from orders.services.winkel_open import winkel_status
from pricing.services import resolve_price
from pricing.utils import price_excl_to_incl, quantize_for_display
from production.models import Weekdag
from production.services.winkelstand import winkelstand
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from datetime import datetime

    from core.models import Tenant
    from orders.models import PickupLocation

CACHE_SECONDEN = 30
ONZICHTBAAR: dict[str, Any] = {"zichtbaar": False}


def _cache_sleutel(tenant: Tenant) -> str:
    return f"vandaag-te-koop:{tenant.pk}"


def _foto(tenant: Tenant, product: Product) -> str | None:
    url = product.image_small_url
    if url and url.startswith("/"):
        return tenant.get_shop_url().rstrip("/") + url
    return url


def _prijzen(tenant: Tenant, producten: dict[int, Product]) -> dict[int, str]:
    """Gastprijs per brood zoals de webshop hem toont (``retail``, incl. btw als die categorie dat doet)."""
    categorie = PriceCategory.objects.filter(tenant=tenant, slug="retail").first()
    if categorie is None:
        return {}
    prijzen: dict[int, str] = {}
    for pk, product in producten.items():
        prijs = resolve_price(product, categorie)
        if prijs is None:
            continue
        if categorie.display_incl_vat and product.vat_category is not None:
            prijs = price_excl_to_incl(prijs, product.vat_category.rate)
        prijzen[pk] = str(quantize_for_display(prijs))
    return prijzen


def _eerstvolgende_besteldag(tenant: Tenant, winkel: PickupLocation) -> str | None:
    """Weekdag van de eerste dag waarop nog besteld kan worden voor afhalen in de winkel."""
    datums = get_available_dates(
        tenant.cutoff_time,
        days_ahead=21,
        open_days=winkel.open_days or None,
        order_cutoff_days=tenant.order_cutoff_days,
        blocked_dates=set(blocked_dates_for(tenant, winkel)),
        location=winkel,
    )
    return str(Weekdag(datums[0].weekday()).label) if datums else None


def vandaag_te_koop(tenant: Tenant, nu: datetime | None = None) -> dict[str, Any]:
    """Het openbare antwoord, hooguit een halve minuut oud (cache per bakkerij)."""
    # audit: geen gebruikersactie - readonly berekening voor de website
    if not tenant.vandaag_te_koop_publiek:
        return ONZICHTBAAR
    if nu is None:
        bewaard: dict[str, Any] | None = cache.get(_cache_sleutel(tenant))
        if bewaard is not None:
            return bewaard
    payload = _bouw(tenant, nu or timezone.now())
    if nu is None:
        cache.set(_cache_sleutel(tenant), payload, CACHE_SECONDEN)
    return payload


def _bouw(tenant: Tenant, moment: datetime) -> dict[str, Any]:
    status = winkel_status(tenant, moment)
    if not status.open or status.locatie is None or status.sluit_om is None:
        return ONZICHTBAAR
    vrij = {
        regel.product_id: regel
        for regel in winkelstand(tenant, timezone.localtime(moment).date())
        if regel.vrij > 0
    }
    if not vrij:
        return ONZICHTBAAR
    producten = {
        product.pk: product
        for product in Product.objects.filter(tenant=tenant, pk__in=list(vrij)).select_related(
            "vat_category"
        )
    }
    prijzen = _prijzen(tenant, producten)
    brandkit = BrandKit.load(tenant)
    whatsapp = re.sub(r"\D", "", brandkit.whatsapp_number or "")
    payload: dict[str, Any] = {
        "zichtbaar": True,
        "bijgewerkt": timezone.localtime(moment).isoformat(timespec="seconds"),
        "sluit_om": status.sluit_om.strftime("%H:%M"),
        "broden": [
            {
                "id": pk,
                "naam": regel.naam,
                "vrij": regel.vrij,
                "foto": _foto(tenant, producten[pk]),
                "prijs": prijzen.get(pk),
            }
            for pk, regel in vrij.items()
            if pk in producten
        ],
        "whatsapp": whatsapp or None,
        "telefoon": (tenant.company_phone or "").strip() or None,
        "bestel_url": tenant.get_shop_url(),
        "bestel_dag": _eerstvolgende_besteldag(tenant, status.locatie),
    }
    if tenant.vandaag_reserveren:
        # Reserveer direct: de knop vervangt bellen en appen (keuze van de productowner 15 nov 2026).
        payload["reserveer_url"] = tenant.get_shop_url().rstrip("/") + "/vandaag/reserveer/"
        payload["whatsapp"] = None
        payload["telefoon"] = None
    return payload
