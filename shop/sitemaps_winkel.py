"""Winkelsitemap (docs/features/winkelpaginas.md, "Sitemap").

Alle winkelpagina's op het publieke domein: overzicht, categorieen, producten en de
kennispagina's (bloemtypen als er getypte producten zijn, een oogstjaar als er analyses zijn). ``lastmod``
is eerlijk: de laatste wijziging van het product of een van zijn prijzen (ook die van de
zakken), niet van de voorraad. Zo ziet een zoekmachine alleen een nieuwe datum als er
werkelijk iets aan de pagina veranderde.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import sitemap as django_sitemap_view
from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse

from core.models import Tenant
from products.models import Product
from products.services.slug import zet_slugs_vast
from shop.services.kennispagina import kennis_in_sitemap
from shop.services.winkel_toegang import doorsturen_naar_publiek, publiek_domein
from shop.services.winkeloverzicht import zichtbare_categorieen, zichtbare_producten


def laatste_wijziging(product: Product) -> datetime:
    """Laatste wijziging van product, zakken of prijzen (alles geprefetcht)."""
    momenten = [product.updated_at]
    for bron in [product, *product.variants.all()]:
        momenten.append(bron.updated_at)
        momenten.extend(p.updated_at for p in bron.prices.all())
    return max(momenten)


class WinkelSitemap(Sitemap[Any]):
    protocol = "https"
    tenant: Tenant

    def items(self) -> list[tuple[str, str, datetime | None]]:
        rijen: list[tuple[str, str, datetime | None]] = [("overzicht", "", None)]
        rijen += [("categorie", c.slug, None) for c in zichtbare_categorieen(self.tenant)]
        producten = zichtbare_producten(self.tenant).prefetch_related("prices", "variants__prices")
        rijen += [("product", p.slug or "", laatste_wijziging(p)) for p in producten]
        rijen += [
            (f"kennis-{soort}", str(jaar or ""), None)
            for soort, jaar in kennis_in_sitemap(self.tenant)
        ]
        return rijen

    def location(self, item: tuple[str, str, datetime | None]) -> str:
        soort, slug, _ = item
        if soort == "overzicht":
            return reverse("shop-winkel")
        if soort == "kennis-bloemtypen":
            return reverse("shop-winkel-kennis-bloemtypen")
        if soort == "kennis-verkooppunten":
            return reverse("shop-winkel-verkooppunten")
        if soort == "kennis-bloemkiezer":
            return reverse("shop-winkel-bloemkiezer")
        if soort == "kennis-bloemkiezer-keuze":
            return reverse("shop-winkel-bloemkiezer-keuze", args=[slug])
        if soort == "kennis-watertemperatuur":
            return reverse("shop-winkel-kennis-watertemperatuur")
        if soort == "kennis-vragen":
            return reverse("shop-winkel-kennis-vragen")
        if soort == "kennis-vraag":
            return reverse("shop-winkel-kennis-vraag", args=[slug])
        if soort == "kennis-artikel":
            return reverse("shop-winkel-kennis-artikel", args=[slug])
        if soort == "kennis-oogst":
            return reverse("shop-winkel-kennis-oogst", args=[int(slug)])
        return reverse("shop-winkel-product", args=[slug])

    def lastmod(self, item: tuple[str, str, datetime | None]) -> datetime | None:
        return item[2]

    def get_domain(self, site: Any | None = None) -> str:
        return publiek_domein(self.tenant) or str(self.tenant.get_shop_domain())


def winkel_sitemap_view(request: HttpRequest) -> HttpResponse:
    """``/winkel/sitemap.xml``; zelfde proxyregel als de pagina's, 404 met het vinkje uit."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not tenant.winkelpaginas_aan:
        raise Http404
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    # Wat in de sitemap staat is gepubliceerd: het adres ligt vanaf nu vast (ook bij hernoemen).
    zet_slugs_vast(zichtbare_producten(tenant))
    sitemap = WinkelSitemap()
    sitemap.tenant = tenant
    return django_sitemap_view(request, {"winkel": sitemap})
