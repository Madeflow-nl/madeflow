"""Artikelen in de kennisrubriek (docs/features/winkelpaginas.md, "Artikelen").

``/winkel/kennis/<slug>/`` toont één gepubliceerd verhaal van de bakker met tussenkoppen en de
knoppen onderaan. Zelfde proxy- en canonical-regels als de andere kennispagina's.
"""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from shop.seo_kennis import artikel_jsonld
from shop.services.kennisartikelen import artikelpagina
from shop.services.productpagina import NietGevonden
from shop.services.winkel_toegang import doorsturen_naar_publiek, klaar_voor_proxy
from shop.views.winkel import _jasje, _kennis_kruimels, _meta


def kennis_artikel(request: HttpRequest, slug: str) -> HttpResponse:
    """``/winkel/kennis/<slug>/``: één artikel, als ``Article`` met de hele tekst."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        pagina = artikelpagina(tenant, slug)
    except NietGevonden as fout:
        raise Http404 from fout
    artikel = pagina.artikel
    meta = _meta(
        request,
        title_suffix=artikel.titel,
        description=artikel.beschrijving,
        og_type="article",
    )
    url = meta["meta_canonical_url"]
    jsonld = artikel_jsonld(
        url=url,
        titel=artikel.titel,
        beschrijving=artikel.beschrijving,
        tekst="\n\n".join(b.tekst for b in pagina.blokken),
        tenant=tenant,
        kruimels=_kennis_kruimels(request, artikel.titel, url),
        gepubliceerd=artikel.aangemaakt_op.date().isoformat(),
        gewijzigd=artikel.gewijzigd_op.date().isoformat(),
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_kennis_artikel.html",
        {**_jasje(request), **meta, "pagina": pagina, "jsonld": jsonld},
    )
    return klaar_voor_proxy(request, tenant, antwoord)
