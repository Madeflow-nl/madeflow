"""``/kaart/``: het hele assortiment als menukaart, alleen om te bekijken.

docs/features/website-stekkerdoos.md, "Menukaart". Voor een zaak waar gasten niet online bestellen
(een ijssalon, een lunchroom): de kaart met prijzen per groep, zonder afhaaldag of mandje. Leest
alleen de stekkerdoos (``site_gegevens`` en ``assortiment``), dus dezelfde zichtbaarheidsregel en
consumentenprijs als de voorpagina en ``/llms.txt``, plus wat alleen aan de kassa te koop is
(``met_kassa``). Sjabloon: maatwerk, dan ontwerp, dan thema.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from core.decorators import requires_tenant
from core.models import Tenant
from shop.seo import build_meta_context
from shop.services.site import Assortimentregel


@dataclass(frozen=True)
class Kaartgroep:
    naam: str
    regels: tuple[Assortimentregel, ...]


def kaartgroepen(regels: tuple[Assortimentregel, ...]) -> tuple[Kaartgroep, ...]:
    """De regels per categorie, in de volgorde van het assortiment; zonder categorie onderaan."""
    groepen: dict[str, list[Assortimentregel]] = {}
    for regel in regels:
        groepen.setdefault(regel.categorie, []).append(regel)
    zonder = groepen.pop("", None)
    uit = [Kaartgroep(naam=naam, regels=tuple(lijst)) for naam, lijst in groepen.items()]
    if zonder:
        uit.append(Kaartgroep(naam="", regels=tuple(zonder)))
    return tuple(uit)


@requires_tenant
def kaart(request: HttpRequest, tenant: Tenant) -> HttpResponse:
    """De menukaart; alleen met het website-thema, want het sjabloon bouwt daarop voort."""
    if not tenant.website_theme_enabled:
        raise Http404
    from branding.models import BrandKit
    from shop.services.ontwerpen import kies_sjabloon
    from shop.services.site import assortiment, site_gegevens

    taal = request.LANGUAGE_CODE
    brandkit = BrandKit.load(tenant)
    context = {
        **build_meta_context(
            request=request,
            tenant=tenant,
            title_suffix="Kaart",
            description=f"De kaart van {tenant.name}, met prijzen.",
        ),
        "site": site_gegevens(tenant, taal),
        # De kaart van de zaak: ook wat alleen aan de kassa te koop is.
        "kaart": kaartgroepen(assortiment(tenant, taal, met_kassa=True)),
    }
    return render(request, kies_sjabloon(tenant, brandkit.website_ontwerp, "kaart.html"), context)
