from __future__ import annotations

from django.http import HttpRequest, HttpResponse

from shop.seo import is_indexable_shop_host
from shop.services.winkel_toegang import publiek_domein


def robots_txt(request: HttpRequest) -> HttpResponse:
    """robots.txt voor de webshop.

    Op het canonieke live-domein: crawlen toegestaan, niet-indexeerbare paden
    (winkelwagen, betaling, admin) op Disallow, met verwijzing naar de sitemap.
    Op elke staging- (``{slug}.madeflow.nl``) of demo-spiegel: volledig
    ``Disallow: /`` zonder sitemap, zodat een nog-niet-live of demo-winkel niet
    in de zoekmachine belandt. Gate via ``is_indexable_shop_host`` (single source
    met de ``noindex``-meta).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if not is_indexable_shop_host(tenant, request.get_host()):
        return HttpResponse(
            "User-agent: *\nDisallow: /\n",
            content_type="text/plain; charset=utf-8",
        )

    domain = tenant.get_shop_domain()
    lines = [
        "User-agent: *",
        "Allow: /",
        "",
        "Disallow: /bestellen/",
        "Disallow: /winkelwagen/",
        "Disallow: /betaling/",
        "Disallow: /bestelling/",
        "Disallow: /bevestiging/",
        "Disallow: /api/",
        "Disallow: /admin/",
        "Disallow: /kassa/",
        "Disallow: /inbox/",
        "",
        f"Sitemap: https://{domain}/sitemap.xml",
    ]
    # De winkelsitemap noemt de productpagina's (de productsitemap is dan leeg, shop/sitemaps.py);
    # alleen als ze hier staan en niet op het hoofddomein (ADR-0016).
    if tenant.winkelpaginas_aan and not publiek_domein(tenant):
        lines.append(f"Sitemap: https://{domain}/winkel/sitemap.xml")
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


def robots_txt_website(request: HttpRequest) -> HttpResponse:
    """robots.txt van de website op het hoofddomein: alles mag, behalve de API."""
    from core.hostnames import website_domein

    tenant = request.tenant  # type: ignore[attr-defined]
    if not is_indexable_shop_host(tenant, request.get_host()):
        return HttpResponse(
            "User-agent: *\nDisallow: /\n", content_type="text/plain; charset=utf-8"
        )
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /api/",
        "",
        f"Sitemap: https://{website_domein(tenant)}/sitemap.xml",
    ]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


def llms_txt(request: HttpRequest) -> HttpResponse:
    """``/llms.txt``: de site als platte tekst voor AI-zoekers, uit de stekkerdoos.

    Alleen op een indexeerbaar domein (zelfde poort als robots.txt); elders 404, zodat een
    demo- of staging-winkel niet in AI-antwoorden belandt.
    """
    from django.http import Http404
    from django.utils import translation

    from shop.services.site import als_tekst, assortiment, site_gegevens

    tenant = request.tenant  # type: ignore[attr-defined]
    if not is_indexable_shop_host(tenant, request.get_host()):
        raise Http404
    basis = f"{request.scheme}://{request.get_host()}"
    # Altijd Nederlands, los van de bezoeker: de vaste woorden zijn Nederlands, en een publiek
    # gecacht antwoord mag niet per bezoekerstaal verschillen (geen Vary nodig).
    with translation.override("nl"):
        tekst = als_tekst(site_gegevens(tenant, "nl"), basis, assortiment(tenant, "nl"))
    antwoord = HttpResponse(tekst, content_type="text/markdown; charset=utf-8")
    antwoord["Cache-Control"] = "public, max-age=600"
    return antwoord
