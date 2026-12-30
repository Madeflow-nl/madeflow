"""Vraagpagina's in de winkel (docs/features/winkelpaginas.md, "Vraagpagina's").

``/winkel/kennis/vragen/`` toont alle gepubliceerde vragen per onderwerp, ``.../<slug>/`` één
vraag met het antwoord in de eerste alinea, de producten erbij, verwante vragen en de artikelen
over hetzelfde onderwerp. Zelfde
proxy- en canonical-regels als de andere kennispagina's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse

from products.models import Product
from shop.seo_kennis import vraag_jsonld, vragen_jsonld
from shop.services.kennisartikelen import artikelen_over
from shop.services.kennisvragen import alineas, vraagpagina, vragen_per_onderwerp
from shop.services.productpagina import NietGevonden
from shop.services.winkel_toegang import canonieke_basis, doorsturen_naar_publiek, klaar_voor_proxy
from shop.services.winkeloverzicht import zichtbare_producten
from shop.views.winkel import _kennis_kruimels, _meta
from shop.zoektekst import vraag_beschrijving
from sourcing.services.bio_claim import bio_producten

if TYPE_CHECKING:
    from core.models import Tenant

TITEL = "Vragen over desem, bloem en brood bakken"
TITEL_BIO = "Vragen over desem, biologische bloem en brood bakken"


def _bio_meel(tenant: Tenant, producten: QuerySet[Product]) -> list[Product]:
    """Meel en bloem (product met kenmerk Type) uit ``producten`` die biologisch mogen heten."""
    getypt = producten.filter(kenmerken__sleutel__iexact="type").distinct().order_by("name")
    return bio_producten(tenant.pk, getypt)


def kennis_vragen(request: HttpRequest) -> HttpResponse:
    """``/winkel/kennis/vragen/``: alle vragen per onderwerp, als ``FAQPage``."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        onderwerpen = vragen_per_onderwerp(tenant)
    except NietGevonden as fout:
        raise Http404 from fout
    bio = bool(
        _bio_meel(tenant, zichtbare_producten(tenant).filter(kennisvragen__gepubliceerd=True))
    )
    titel = TITEL_BIO if bio else TITEL
    meta = _meta(
        request,
        title_suffix=titel,
        description=(
            f"Echte vragen uit de workshops van {tenant.name} over desem, temperatuur, "
            f"{'biologische ' if bio else ''}bloem en meel, met het antwoord van de bakker."
        ),
        og_type="article",
    )
    url = meta["meta_canonical_url"]
    basis = canonieke_basis(request, tenant)
    jsonld = vragen_jsonld(
        url=url,
        tenant=tenant,
        kruimels=_kennis_kruimels(request, "Vragen", url),
        vragen=[
            (
                v.vraag,
                " ".join(alineas(v.antwoord)),
                f"{basis}{reverse('shop-winkel-kennis-vraag', args=[v.slug])}",
            )
            for o in onderwerpen
            for v in o.vragen
        ],
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_kennis_vragen.html",
        {**meta, "onderwerpen": onderwerpen, "titel": titel, "jsonld": jsonld},
    )
    return klaar_voor_proxy(request, tenant, antwoord)


def kennis_vraag(request: HttpRequest, slug: str) -> HttpResponse:
    """``/winkel/kennis/vragen/<slug>/``: één vraag, antwoord eerst, producten en verwante vragen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        pagina = vraagpagina(tenant, slug)
    except NietGevonden as fout:
        raise Http404 from fout
    vraag = pagina.vraag
    meta = _meta(
        request,
        title_suffix=vraag.vraag,
        description=vraag_beschrijving(
            pagina.alineas[0][:300],
            [
                p.name
                for p in _bio_meel(
                    tenant,
                    zichtbare_producten(tenant).filter(pk__in=[p.pk for p in pagina.producten]),
                )
            ],
        ),
        og_type="article",
    )
    url = meta["meta_canonical_url"]
    basis = canonieke_basis(request, tenant)
    overzicht_url = f"{basis}{reverse('shop-winkel-kennis-vragen')}"
    jsonld = vraag_jsonld(
        url=url,
        vraag=vraag.vraag,
        antwoord=" ".join(pagina.alineas),
        tenant=tenant,
        kruimels=[*_kennis_kruimels(request, "Vragen", overzicht_url), (vraag.vraag, url)],
        producten=[
            (p.name, f"{basis}{reverse('shop-winkel-product', args=[p.slug])}")
            for p in pagina.producten
        ],
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_kennis_vraag.html",
        {
            **meta,
            "pagina": pagina,
            "jsonld": jsonld,
            "artikelen": artikelen_over(tenant, vraag.onderwerp),
        },
    )
    return klaar_voor_proxy(request, tenant, antwoord)
