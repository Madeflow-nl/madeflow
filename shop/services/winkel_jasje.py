"""Welk jasje een winkelpagina krijgt (ADR-0016, docs/features/winkelpaginas.md "Op het bestel-domein").

Staan de winkelpagina's op het webshopdomein (``publiek_domein()`` leeg), dan krijgen ze het
jasje van de webshop: kop met zoekbalk, vast mandje, voet. Via de proxy op het hoofddomein
blijft het thema-jasje (ADR-0015). Eén regel, geen eigen vlag.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from core.models import Tenant
from shop.services.winkel_toegang import publiek_domein
from shop.services.winkelweergave import winkel_context


def in_webshopjasje(tenant: Tenant) -> bool:
    """True als de winkelpagina's in de webshop zelf staan (en dus het webshopjasje krijgen)."""
    # audit: geen gebruikersactie - pure afleiding uit tenantvelden
    return not publiek_domein(tenant)


def webshopjasje_context(request: HttpRequest, tenant: Tenant) -> dict[str, Any]:
    """Wat het mandje en de mandbalk van de webshop nodig hebben (zelfde sleutels als het assortiment).

    Eén query: het klantaccount (op rekening bestellen verbergt de verzendbalk).
    """
    # audit: geen gebruikersactie - leest context voor de weergave
    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    drempel = tenant.free_shipping_threshold
    return {
        "free_shipping_threshold": drempel,
        # JS-veilig: geen komma uit de Nederlandse notatie.
        "free_shipping_threshold_js": str(drempel) if drempel is not None else "null",
        "allows_on_account": bool(
            account
            and account.is_active
            and account.tenant_id == tenant.pk
            and account.allows_on_account
        ),
        # Het jasje heeft altijd de opmaak met het mandje rechts (page-layout--winkel), ook
        # bij een winkel met rasterweergave; de mandjes volgen die opmaak, anders staat er
        # op desktop ook de mandbalk onderin (testserver 8 nov).
        "winkel": {**winkel_context(tenant), "weergave": "rijen", "rijen": True},
    }


def dagvenster_aan(request: HttpRequest, tenant: Tenant, product: Any) -> bool:
    """Vraagt "In het mandje" op de productpagina eerst afhaalpunt en dag, in een venster?

    Alleen bij vers brood (``niet_per_post``) met "Eerst de dag vragen" aan, voor een
    particuliere bezoeker die kan afhalen. Een zakelijke klant (eigen prijscategorie,
    soms een bezorgdag), een gesloten winkel of de demo-rondleiding houden de link naar
    het assortiment: daar staat de keuze die bij hen past. Fail-closed: bij twijfel de link.
    """
    # audit: geen gebruikersactie - pure afleiding voor de weergave
    if not (product.niet_per_post and tenant.webshop_dag_vooraf):
        return False
    from accounts.utils import get_customer_account
    from pricing.services import get_effective_fulfilment_mode
    from products.models import PriceCategory
    from shop.middleware_winkel_dicht import winkel_is_dicht

    if winkel_is_dicht(request) or request.session.get("demo_tour"):
        return False
    account = get_customer_account(request)
    actief = account if account and account.is_active else None
    categorie: PriceCategory | None
    if actief is not None:
        categorie = actief.customer.price_category
        if categorie is not None and categorie.slug != "retail":
            return False
    else:
        categorie = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    return get_effective_fulfilment_mode(tenant, categorie, actief) != "delivery_only"
