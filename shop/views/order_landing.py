"""Order landing page — date + location selection before browsing."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext

from accounts.utils import get_customer_account
from branding.models.brandkit import STANDAARD_WELKOM_REGEL2
from branding.services.brandkit import get_brandkit
from core.logging import get_logger
from orders.models import PickupLocation
from pricing.services import get_effective_fulfilment_mode
from products.models import PriceCategory
from shop.forms_deur import DeurQueryForm
from shop.seo import build_meta_context
from shop.services import deur as deur_svc
from shop.zoektekst import opsomming, unieke_plekken

logger = get_logger(__name__)


def _welkom_regel2(tenant: Any) -> str:
    """Tweede welkomstregel: de standaard volgt de paginataal, een eigen tekst blijft letterlijk."""
    brandkit = get_brandkit(tenant)
    if brandkit is None:
        return ""
    if brandkit.order_welcome_line2 == STANDAARD_WELKOM_REGEL2:
        return gettext(
            "Kies hieronder je afhaallocatie en een dag, dan stellen we het assortiment voor je samen."
        )
    return brandkit.order_welcome_line2


def order_landing(request: HttpRequest) -> HttpResponse:
    """Landing page where customer picks a date and location."""
    from shop.views.checkout import _remember_promo_link, _take_promo_link

    tenant = request.tenant  # type: ignore[attr-defined]
    _remember_promo_link(request, tenant)  # ook een link rechtstreeks naar deze pagina
    promo_link_code = _take_promo_link(request, tenant)  # dagkeuze telt het cadeau mee

    locations = (
        PickupLocation.objects.for_tenant(tenant).bookable_on(timezone.localdate()).order_by("name")
    )
    if not locations:
        # Beslispunt-log: geen actief afhaalpunt = klant kan geen datum/locatie
        # kiezen en dus niet bestellen. Tenant + request-id komen gratis via de
        # logging-filter.
        logger.info("order_landing_no_pickup_locations")

    plekken = unieke_plekken([loc.name for loc in locations])
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=gettext("Online bestellen"),
        description=(
            f"Bestel online bij {tenant.name}. Kies je dag en waar je afhaalt"
            + (f": {opsomming(plekken)}." if plekken else ".")
        ),
    )

    # Determine customer type for adaptive landing
    account = get_customer_account(request)
    if account:
        price_category: PriceCategory | None = account.customer.price_category
        first_name = (account.customer.name or "").split()[0] if account.customer.name else ""
        if price_category and price_category.slug != "retail":
            customer_type = "business"
        else:
            customer_type = "retail"
    else:
        customer_type = "anonymous"
        first_name = ""
        price_category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()

    fulfilment_mode = get_effective_fulfilment_mode(tenant, price_category, account)
    actief = account if account and account.is_active else None
    deuren = deur_svc.deuren_aan(tenant, price_category, actief)
    gekozen = deur_svc.gekozen_deur(request)
    # Elke binnenkomst begint bij de deuren, ook na een eerdere keuze in deze sessie
    # (1 nov). Alleen direct na de deur Brood (?brood=1) volgen dag en afhaalpunt.
    query = DeurQueryForm(request.GET).schoon()
    net_brood = gekozen == deur_svc.OPHALEN and query["brood"] and not query["kies"]
    toon_deuren = deuren and not net_brood

    return render(
        request,
        "webshop/order_landing.html",
        {
            **meta,
            "pickup_locations": locations,
            "promo_link_code": promo_link_code,
            "hosting_mode": tenant.hosting_mode,
            "customer_type": customer_type,
            "customer_first_name": first_name,
            "fulfilment_mode": fulfilment_mode,
            "is_authenticated": request.user.is_authenticated,
            "deuren_aan": deuren,
            "deur_fotos": deur_svc.deur_fotos(tenant) if toon_deuren else {},
            "toon_deuren": toon_deuren,
            "welkom_regel2": _welkom_regel2(tenant),
            "deeplink_product": query["product"] if net_brood else None,
            "deeplink_variant": query["variant"] if net_brood else None,
        },
    )


def kies_deur(request: HttpRequest, deur: str) -> HttpResponse:
    """Zet de deur in de sessie en stuur door: ophalen naar dag en afhaalpunt, post naar de winkel."""
    # audit: geen gebruikersactie - sessievoorkeur, geen data
    if deur not in deur_svc.DEUREN:
        return redirect("shop-order-landing")
    deur_svc.zet_deur(request, deur)
    # Een actiecode (?code=, bv. via een oude link van een verhuisde winkel) gaat mee door de deur.
    query = DeurQueryForm(request.GET).schoon()
    code = str(query["code"])
    extra = f"&code={code}" if code else ""
    if deur == deur_svc.POST:
        # Een productlink (winkelpagina, een oude link van een verhuisde winkel) of categorie komt na de deur
        # op die plek uit; de gekozen zak gaat mee.
        if query["product"]:
            waar = f"?product={query['product']}"
            if query["variant"]:
                waar += f"&variant={query['variant']}"
        elif query["categorie"]:
            waar = f"?categorie={query['categorie']}"
        else:
            waar = "?browse=1"
        return redirect(reverse("shop-products") + waar + extra)
    # Brood vanaf een winkelpagina: na dag en afhaalpunt opent dat brood, met de gekozen zak.
    if query["product"]:
        extra += f"&product={query['product']}"
        if query["variant"]:
            extra += f"&variant={query['variant']}"
    return redirect(reverse("shop-order-landing") + "?brood=1" + extra)
