"""Winkelweergave per webshop (docs/features/winkelweergave.md)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.translation import gettext

if TYPE_CHECKING:
    from core.models import Tenant


def synoniem_groepen(tekst: str) -> list[list[str]]:
    """Synoniemen als groepen kleine letters; een groep van één woord valt weg.

    Contract: puur, geen queries. Invoer is ``Tenant.winkel_synoniemen`` (één groep
    per regel, komma's ertussen); dubbele woorden binnen een groep tellen één keer.
    """
    groepen: list[list[str]] = []
    for regel in tekst.splitlines():
        groep: list[str] = []
        for woord in regel.split(","):
            schoon = " ".join(woord.split()).lower()
            if schoon and schoon not in groep:
                groep.append(schoon)
        if len(groep) > 1:
            groepen.append(groep)
    return groepen


STANDAARD_EVEN_OP = "Uitverkocht"


def tekst_even_op(eigen: str) -> str:
    """Tekst bij een product dat op is, in de taal van het verzoek (46T004).

    De modelstandaard staat bij elke tenant opgeslagen; precies die (of leeg) is vaste
    platformtekst en volgt de vertaling. Een eigen tekst van de bakker blijft letterlijk.
    """
    if not eigen or eigen == STANDAARD_EVEN_OP:
        return gettext("Uitverkocht")
    return eigen


def winkel_context(tenant: Tenant) -> dict[str, Any]:
    """Wat de winkelpagina over de weergave nodig heeft; alleen tenant-velden, geen query."""
    return {
        "weergave": tenant.winkel_weergave,
        "rijen": tenant.winkel_weergave == "rijen",
        "synoniemen": synoniem_groepen(tenant.winkel_synoniemen),
        "tekst_even_op": tekst_even_op(tenant.tekst_even_op),
    }


def ophaal_plaats(tenant: Tenant) -> str:
    """Naam van de enige afhaallocatie die nu boekbaar is, anders leeg.

    Voor de lege lade: "Per post bezorgd, of gratis op te halen in X". Bij meer
    locaties geen naam (dan zou één ervan willekeurig zijn). Eén query.
    """
    from orders.models import PickupLocation

    namen = list(
        PickupLocation.objects.for_tenant(tenant)
        .filter(is_active=True)
        .bookable_on(timezone.localdate())
        .values_list("name", flat=True)[:2]
    )
    return namen[0] if len(namen) == 1 else ""


def lege_lade_tekst(fulfilment_mode: str, plaats: str) -> str:
    """Hele zin onder "Je mandje is nog leeg": hoe de klant het krijgt. Puur.

    In de taal van het verzoek (46T005); de plaatsnaam is tenantcontent en blijft letterlijk.
    """
    if fulfilment_mode == "pickup_only":
        if plaats:
            return gettext("Gratis op te halen in %(plaats)s.") % {"plaats": plaats}
        return gettext("Gratis op te halen.")
    if fulfilment_mode == "delivery_only":
        return gettext("Per post bezorgd.")
    if plaats:
        return gettext("Per post bezorgd, of gratis op te halen in %(plaats)s.") % {
            "plaats": plaats
        }
    return gettext("Per post bezorgd, of gratis op te halen.")


def venster_verzendregel(fulfilment_mode: str, plaats: str, post: bool) -> str:
    """Regel in het productvenster: alleen de opties die deze klant echt heeft. Puur.

    ``post`` = deze klant bestelt per post zonder dag; anders heet het bezorgen.
    Hele zinnen in de taal van het verzoek (46T007); de plaatsnaam blijft letterlijk.
    """
    waarden = {"plaats": plaats}
    if fulfilment_mode == "pickup_only":
        if plaats:
            return gettext("Gratis ophalen in %(plaats)s.") % waarden
        return gettext("Gratis ophalen.")
    if fulfilment_mode == "delivery_only":
        return gettext("Per post bezorgd.") if post else gettext("We bezorgen het bij je.")
    if post:
        if plaats:
            return (
                gettext("Per post of gratis ophalen in %(plaats)s. Dat kies je bij het afrekenen.")
                % waarden
            )
        return gettext("Per post of gratis ophalen. Dat kies je bij het afrekenen.")
    if plaats:
        return (
            gettext("Bezorgen of gratis ophalen in %(plaats)s. Dat kies je bij het afrekenen.")
            % waarden
        )
    return gettext("Bezorgen of gratis ophalen. Dat kies je bij het afrekenen.")


def categorie_tegels(tenant: Tenant) -> list[dict[str, str]]:
    """Categorieën voor de 404: naam, slug en de foto van het eerste product met foto.

    Contract: twee queries, tenant-gescoped. Alleen categorieën die in de webshop
    staan en een product hebben dat de winkel ook toont (geen alleen-kassa, met een
    beschikbare standaardprijs); volgorde zoals de tabs.
    Zonder foto een lege ``foto`` (de tegel toont dan een rustig vlak).
    """
    from products.models import Product, ProductCategory
    from products.services.thumbnails import thumbnail_url_for_name

    fotos: dict[int, str] = {}
    met_product: set[int] = set()
    # Zelfde zichtbaarheid als de winkel: geen alleen-kassa, binnen de periode en
    # met een beschikbare standaardprijs (koude blik 6 okt).
    rijen = (
        Product.objects.for_tenant(tenant)
        .filter(
            is_active=True,
            parent__isnull=True,
            is_shipping_fee=False,
            prices__category__is_default=True,
            prices__is_available=True,
        )
        .visible_for_customer()
        .exclude(categories=None)
        .order_by("webshop_order", "name")
        .values_list("categories", "image")
    )
    for cat_id, image in rijen:
        met_product.add(cat_id)
        if image and cat_id not in fotos:
            fotos[cat_id] = image
    opslag = Product._meta.get_field("image").storage
    tegels: list[dict[str, str]] = []
    for cat in (
        ProductCategory.objects.for_tenant(tenant)
        .filter(is_active=True, show_in_webshop=True, pk__in=met_product)
        .order_by("display_order", "name")
    ):
        foto = fotos.get(cat.pk, "")
        tegels.append(
            {"name": cat.name, "slug": cat.slug, "foto": thumbnail_url_for_name(foto, opslag)}
        )
    return tegels


def kop_zoekbalk(tenant: Tenant) -> dict[str, Any] | None:
    """Wat de zoekbalk in de kop van het website-thema nodig heeft, of None als hij er niet hoort.

    Contract: alleen bij ``winkel_weergave == "rijen"``, want "alle resultaten" landt op
    ``/assortiment/?zoek=``, en dat kent alleen de rijenweergave (besluit 2a in
    het interne plan). Daarnaast de synoniemen van de bakker en de categorieën
    voor de rij onder de zoekbalk, uit ``categorie_tegels`` (twee queries, tenant-gescoped).
    """
    if tenant.winkel_weergave != "rijen":
        return None
    return {
        "synoniemen": synoniem_groepen(tenant.winkel_synoniemen),
        "categorieen": categorie_tegels(tenant),
    }
