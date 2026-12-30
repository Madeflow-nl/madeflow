"""Openbare winkelpagina's (docs/features/winkelpaginas.md). Alleen HTTP; inhoud uit de service."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseGone
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers

from branding.models import BrandKit
from core.models import Tenant
from products.services.translated_content import toon_vertaald
from shop.forms_winkel import WatertemperatuurForm, WinkelPaginaForm, WinkelVariantForm
from shop.seo import build_meta_context
from shop.seo_kennis import (
    bloemadvies_jsonld,
    bloemkiezer_jsonld,
    bloemtypen_jsonld,
    oogst_jsonld,
    verkooppunten_jsonld,
    watertemperatuur_jsonld,
)
from shop.seo_recept import recept_jsonld
from shop.seo_winkel import (
    overzicht_beschrijving,
    winkel_product_jsonld,
    winkeloverzicht_jsonld,
)
from shop.services.bloemkiezer import KEUZES, bloemadvies, bloemadvies_voor
from shop.services.deur import winkel_bestellink, winkel_bestellinks
from shop.services.kennisartikelen import artikelen_over
from shop.services.kennispagina import bloemtypen, oogst, recepten_met_inhoud
from shop.services.productpagina import (
    NietGevonden,
    Productpagina,
    Verdwenen,
    bouw_productpagina,
)
from shop.services.receptpagina import Receptweergave, bouw_receptweergave, recept_producten
from shop.services.verkooppunten import VERKOOP_INTRO, verkooppunten, verkooppunten_voor
from shop.services.watertemperatuur import KNEDEN, rekenhulp_invoer, voorbeelden
from shop.services.winkel_jasje import dagvenster_aan, in_webshopjasje, webshopjasje_context
from shop.services.winkel_toegang import (
    canonieke_basis,
    canonieke_basis_voor_tenant,
    doorsturen_naar_publiek,
    klaar_voor_proxy,
)
from shop.services.winkelfeed import feed_xml
from shop.services.winkeloverzicht import categoriepagina, overzicht, verwant
from shop.services.winkelverzending import laad_verzendbeleid
from shop.zoektekst import (
    categorie_beschrijving,
    categorie_titel,
    plaatsen_titel,
    product_beschrijving,
    product_titel,
    recept_beschrijving,
    recept_titel,
)
from sourcing.services.bio_claim import bio_producten


def _bio(tenant: Tenant, producten: Any) -> bool:
    """Mag deze pagina "biologisch" in titel en beschrijving zetten? Alleen met een geldig eigen
    certificaat en minstens één product dat zelf bio mag heten (fail-closed, één query)."""
    return bool(bio_producten(tenant.pk, producten))


def _meta(request: HttpRequest, **kwargs: Any) -> dict[str, Any]:
    """Meta-context met de canonical op het publieke domein (nooit het bestel-domein)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(request=request, tenant=tenant, **kwargs)
    meta["meta_canonical_url"] = f"{canonieke_basis(request, tenant)}{request.path}"
    return meta


def _jasje(request: HttpRequest) -> dict[str, Any]:
    """Op het webshopdomein: de webshopbasis met mandje (ADR-0016); via de proxy niets (thema)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not in_webshopjasje(tenant):
        return {}
    return {"basis": "webshop/winkel/basis.html", **webshopjasje_context(request, tenant)}


def _sjabloon(jasje: dict[str, Any], schap: str, thema: str) -> str:
    """In het webshopjasje het schap uit de mockup (ADR-0016), anders de thema-pagina."""
    return schap if jasje else thema


WINKEL_TITEL = "Winkel"
WINKEL_TITEL_BIO = "Winkel, biologisch gecertificeerd"


def winkel_overzicht(request: HttpRequest) -> HttpResponse:
    """``/winkel/``: per categorie de eerste producten, met een link naar de rest."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    jasje = _jasje(request)
    try:
        # In het webshopjasje de schuifrij van het assortiment: alle producten per categorie.
        rijen = overzicht(tenant, per_rij=None) if jasje else overzicht(tenant)
    except NietGevonden as fout:
        raise Http404 from fout
    toon_vertaald(
        tenant=tenant,
        language=request.LANGUAGE_CODE,
        products=[kaart.product for _, kaarten in rijen for kaart in kaarten],
        categories=[categorie for categorie, _ in rijen],
    )
    namen = [categorie.name for categorie, _ in rijen]
    bio = _bio(tenant, [kaart.product for _, kaarten in rijen for kaart in kaarten])
    meta = _meta(
        request,
        title_suffix=WINKEL_TITEL_BIO if bio else WINKEL_TITEL,
        description=overzicht_beschrijving(tenant.name, namen, bio=bio),
    )
    url = meta["meta_canonical_url"]
    basis = canonieke_basis(request, tenant)
    jsonld = winkeloverzicht_jsonld(
        url=url,
        titel=f"Winkel van {tenant.name}",
        kruimels=[(tenant.name, f"{basis}/"), ("Winkel", url)],
        categorieen=[
            (c.name, f"{basis}{reverse('shop-winkel-product', args=[c.slug])}") for c, _ in rijen
        ],
    )
    antwoord = render(
        request,
        _sjabloon(jasje, "webshop/winkel/overzicht.html", "webshop/thema/winkel_overzicht.html"),
        {**jasje, **meta, "rijen": rijen, "jsonld": jsonld},
    )
    return klaar_voor_proxy(request, tenant, antwoord)


def winkel_adres(request: HttpRequest, slug: str) -> HttpResponse:
    """``/winkel/<slug>/``: eerst een product, anders een categorie (productslug wint)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        antwoord = productpagina(request, slug)
    except Http404:
        antwoord = _categorie(request, slug)
    return klaar_voor_proxy(request, tenant, antwoord)


def _categorie(request: HttpRequest, slug: str) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    paginanummer = WinkelPaginaForm(request.GET).schoon()
    try:
        categorie, pagina, rij = categoriepagina(tenant, slug, paginanummer)
    except NietGevonden as fout:
        raise Http404 from fout
    producten = [kaart.product for kaart in rij]
    # "Biologisch" alleen als élk product in het schap het mag dragen, niet alleen deze pagina.
    # Zonder eigen certificaat één query; alleen met certificaat wordt het hele schap gelezen.
    aantal = pagina.paginator.count
    bio = aantal > 0 and len(bio_producten(tenant.pk, pagina.paginator.object_list)) == aantal
    toon_vertaald(
        tenant=tenant,
        language=request.LANGUAGE_CODE,
        products=producten,
        categories=[categorie],
    )
    meta = _meta(
        request,
        title_suffix=categorie_titel(
            categorie.name, te_koop=any(not p.is_digitaal for p in producten), bio=bio
        ),
        description=categorie_beschrijving(
            categorie.name,
            tenant.name,
            pagina.paginator.count,
            [p.name for p in producten[:4]],
            categorie.zoektekst,
            bio=bio,
        ),
    )
    jasje = _jasje(request)
    return render(
        request,
        _sjabloon(jasje, "webshop/winkel/categorie.html", "webshop/thema/winkel_categorie.html"),
        {**jasje, **meta, "categorie": categorie, "pagina": pagina, "kaarten": rij},
    )


def _receptweergave(tenant: Any, product: Any) -> Receptweergave | None:
    """De receptweergave van een recept met inhoud, anders None (gewone productpagina)."""
    if not product.is_digitaal:
        return None
    return bouw_receptweergave(product, recept_producten(tenant, product))


def _recept_artikelen(tenant: Any, weergave: Receptweergave) -> list[Any]:
    """Bloem of meel in het recept: de artikelen over bloem en meel, anders geen (geen query)."""
    return artikelen_over(tenant, "bloem") if weergave.met_meel else []


def _zoektekst(
    tenant: Any, pagina: Productpagina, weergave: Receptweergave | None, beleid: Any
) -> tuple[str, str]:
    """Titel en beschrijving voor het zoekresultaat (shop/zoektekst.py)."""
    if weergave is not None:
        return recept_titel(weergave), recept_beschrijving(weergave, tenant.name)
    per_post = beleid is not None and any(
        z.prijs is not None and beleid.kosten(pagina.product, z.product, z.prijs) is not None
        for z in pagina.zakken
    )
    return product_titel(pagina), product_beschrijving(pagina, per_post=per_post)


def _productkruimels(
    request: HttpRequest, tenant: Tenant, pagina: Any, canonical: str
) -> list[tuple[str, str]]:
    """Kruimelpad van een productpagina: bakkerij, winkel, categorie (als die er is), product."""
    basis = canonieke_basis(request, tenant)
    kruimels = [(tenant.name, f"{basis}/"), ("Winkel", f"{basis}{reverse('shop-winkel')}")]
    if pagina.categorie:
        kruimels.append(
            (
                pagina.categorie.name,
                f"{basis}{reverse('shop-winkel-product', args=[pagina.categorie.slug])}",
            )
        )
    kruimels.append((pagina.product.name, canonical))
    return kruimels


def productpagina(request: HttpRequest, slug: str) -> HttpResponse:
    """Productpagina: één pagina voor mens en machine, leesbaar zonder JavaScript."""
    tenant = request.tenant  # type: ignore[attr-defined]
    gewicht = WinkelVariantForm(request.GET).schoon()
    try:
        pagina = bouw_productpagina(tenant, slug, gewicht)
    except NietGevonden as fout:
        raise Http404 from fout
    except Verdwenen:
        return HttpResponseGone()
    product = pagina.product
    andere = verwant(tenant, product, pagina.categorie)
    toon_vertaald(
        tenant=tenant,
        language=request.LANGUAGE_CODE,
        products=[product, *pagina.recepten, *(kaart.product for kaart in andere)],
        categories=[pagina.categorie] if pagina.categorie else [],
    )
    foto = request.build_absolute_uri(product.image.url) if product.image else ""
    weergave = _receptweergave(tenant, product)
    beleid = None if weergave is not None else laad_verzendbeleid(tenant)
    titel, beschrijving = _zoektekst(tenant, pagina, weergave, beleid)
    meta = _meta(
        request,
        title_suffix=titel,
        description=beschrijving,
        og_type="product",
        og_image_url=foto,
    )
    # Elke zak zijn eigen link: de knop wisselt mee met de zakkeuze (winkel.js).
    links = winkel_bestellinks(request, tenant, product, [z.product for z in pagina.zakken])
    zakkeuzes = list(zip(pagina.zakken, links, strict=True))
    bestel_url = next((link for zak, link in zakkeuzes if zak == pagina.gekozen), None)
    if bestel_url is None:
        bestel_url = winkel_bestellink(request, tenant, product)
    kruimels = _productkruimels(request, tenant, pagina, meta["meta_canonical_url"])
    if weergave is not None:
        return render(
            request,
            "webshop/thema/winkel_recept.html",
            {
                **_jasje(request),
                **meta,
                "pagina": pagina,
                "product": product,
                "recept": weergave,
                "artikelen": _recept_artikelen(tenant, weergave),
                "bestel_url": bestel_url,
                "verwant": andere,
                "jsonld": recept_jsonld(
                    product,
                    weergave,
                    url=meta["meta_canonical_url"],
                    beeld=foto,
                    tenant=tenant,
                    kruimels=kruimels,
                ),
            },
        )
    vps = verkooppunten_voor(product)
    jsonld = winkel_product_jsonld(
        pagina,
        url=meta["meta_canonical_url"],
        beeld=foto,
        tenant=tenant,
        kruimels=kruimels,
        beleid=beleid,
    )
    jasje = webshopjasje_context(request, tenant) if in_webshopjasje(tenant) else None
    return render(
        request,
        "webshop/winkel/product.html" if jasje is not None else "webshop/thema/winkel_product.html",
        {
            **(jasje or {}),
            **meta,
            "pagina": pagina,
            "product": product,
            "bestel_url": bestel_url,
            "dagvenster": jasje is not None and dagvenster_aan(request, tenant, product),
            "zakkeuzes": zakkeuzes,
            "verwant": andere,
            "te_koop": [v for v in vps if not _horeca(v.soort)],
            "op_tafel": [v for v in vps if _horeca(v.soort)],
            "jsonld": jsonld,
        },
    )


def indexnow_sleutel(request: HttpRequest) -> HttpResponse:
    """``/winkel/indexnow.txt``: bewijs voor IndexNow dat de sleutel van deze site is."""
    tenant = request.tenant  # type: ignore[attr-defined]
    sleutel = settings.INDEXNOW_KEY
    if not sleutel or not tenant.winkelpaginas_aan:
        raise Http404
    return HttpResponse(sleutel, content_type="text/plain; charset=utf-8")


def winkel_feed(request: HttpRequest) -> HttpResponse:
    """``/winkel/feed.xml`` voor Merchant Center; zelfde proxyregel als de pagina's."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not tenant.winkelpaginas_aan:
        raise Http404
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    return HttpResponse(feed_xml(tenant), content_type="application/xml; charset=utf-8")


BLOEMTYPEN_TITEL = "Bloemtypen vergeleken: T55, Type 550, tipo 0"
BLOEMTYPEN_TITEL_BIO = "Biologische bloem en meel: T55, T65, T80 en T150 vergeleken"


def _kennis_kruimels(request: HttpRequest, titel: str, url: str) -> list[tuple[str, str]]:
    tenant = request.tenant  # type: ignore[attr-defined]
    basis = canonieke_basis(request, tenant)
    return [
        (tenant.name, f"{basis}/"),
        ("Winkel", f"{basis}{reverse('shop-winkel')}"),
        (titel, url),
    ]


def kennis_bloemtypen(request: HttpRequest) -> HttpResponse:
    """``/winkel/kennis/bloemtypen/``: de T-typen met per type de eigen bloem en meel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        pagina = bloemtypen(tenant)
    except NietGevonden as fout:
        raise Http404 from fout
    bio = _bio(tenant, pagina.producten)
    titel = BLOEMTYPEN_TITEL_BIO if bio else BLOEMTYPEN_TITEL
    soort = "welke biologische bloem en welk meel" if bio else "welke bloem en welk meel"
    meta = _meta(
        request,
        title_suffix=titel,
        description=(
            "Wat T55, T65, T80 en T150 betekenen, hoe ze heten in Duitsland en Italië, "
            f"en {soort} van {tenant.name} bij elk type hoort."
        ),
        og_type="article",
    )
    url = meta["meta_canonical_url"]
    jsonld = bloemtypen_jsonld(
        pagina,
        url=url,
        titel=titel,
        tenant=tenant,
        kruimels=_kennis_kruimels(request, titel, url),
        basis=canonieke_basis(request, tenant),
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_kennis_bloemtypen.html",
        {
            **_jasje(request),
            **meta,
            "pagina": pagina,
            "titel": titel,
            "jsonld": jsonld,
            "artikelen": artikelen_over(tenant, "bloem"),
        },
    )
    return klaar_voor_proxy(request, tenant, antwoord)


def kennis_oogst(request: HttpRequest, jaar: int) -> HttpResponse:
    """``/winkel/kennis/oogst-<jaar>/``: de graananalyses van dat jaar, met uitleg per meting."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        pagina = oogst(tenant, jaar)
    except NietGevonden as fout:
        raise Http404 from fout
    titel = f"Oogst {jaar}, gemeten"
    leveranciers = sorted({m.analyse.supplier.publieke_naam for m in pagina.metingen})
    beschrijving = (
        f"Laboratoriummetingen van het graan van oogst {jaar} waar {tenant.name} mee bakt"
        + (f", van {', '.join(leveranciers)}" if leveranciers else "")
        + ": eiwit, valgetal, Zeleny, hectolitergewicht en vocht, met uitleg per meting."
    )
    meta = _meta(
        request,
        title_suffix=f"Graanmetingen oogst {jaar}: eiwit, valgetal en Zeleny",
        description=beschrijving,
        og_type="article",
        noindex=not pagina.metingen,
    )
    url = meta["meta_canonical_url"]
    jsonld = (
        oogst_jsonld(
            pagina,
            url=url,
            titel=titel,
            beschrijving=beschrijving,
            tenant=tenant,
            kruimels=_kennis_kruimels(request, titel, url),
        )
        if pagina.metingen
        else ""
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_kennis_oogst.html",
        {**_jasje(request), **meta, "pagina": pagina, "titel": titel, "jsonld": jsonld},
    )
    return klaar_voor_proxy(request, tenant, antwoord)


WATER_TITEL = "Watertemperatuur voor je deeg uitrekenen"


def kennis_watertemperatuur(request: HttpRequest) -> HttpResponse:
    """``/winkel/kennis/watertemperatuur/``: de rekenhulp, ook zonder JavaScript (GET)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    if not tenant.winkelpaginas_aan:
        raise Http404
    form = WatertemperatuurForm(request.GET or None)
    invoer = rekenhulp_invoer(form)
    meta = _meta(
        request,
        title_suffix=WATER_TITEL,
        description=(
            "Hoe warm moet het water zijn zodat je deeg op 24 °C uitkomt? Reken het uit met de "
            "temperatuur van je meel, je keuken en je desem, zoals bakkers dat doen."
        ),
    )
    url = meta["meta_canonical_url"]
    antwoord = render(
        request,
        "webshop/thema/winkel_kennis_watertemperatuur.html",
        {
            **_jasje(request),
            **meta,
            "titel": WATER_TITEL,
            "form": form,
            "invoer": invoer,
            "kneden": KNEDEN,
            "voorbeelden": voorbeelden(),
            "recepten": recepten_met_inhoud(tenant),
            "jsonld": watertemperatuur_jsonld(
                url=url,
                titel=WATER_TITEL,
                tenant=tenant,
                kruimels=_kennis_kruimels(request, "Watertemperatuur", url),
            ),
        },
    )
    return klaar_voor_proxy(request, tenant, antwoord)


KIEZER_TITEL = "Welke bloem heb je nodig?"
KIEZER_TITEL_BIO = "Welke biologische bloem heb je nodig?"
KIEZER_BESCHRIJVING = (
    "Zeg wat je wilt bakken: wit brood, volkoren brood, speltbrood, desembrood, pizzadeeg, "
    "koek of je desem voeden. Wij zeggen welke bloem of welk meel je nodig hebt, en waarom."
)
# Korter dan de gewone: die wordt na de eerste zin ingekort, en dan viel "biologisch" weg.
KIEZER_BESCHRIJVING_BIO = (
    "Welke biologische bloem of welk meel past bij wat je bakt? Wit brood, volkoren, spelt, "
    "desembrood, pizza, koek of je desem voeden: ons advies, en waarom."
)


def kennis_bloemkiezer(request: HttpRequest) -> HttpResponse:
    """``/winkel/bloemkiezer/``: de keuzes, elk naar een eigen pagina."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        adviezen = bloemadvies(tenant)
    except NietGevonden as fout:
        raise Http404 from fout
    bio = _bio(tenant, [p for a in adviezen for p, _, _ in a.producten])
    titel = KIEZER_TITEL_BIO if bio else KIEZER_TITEL
    meta = _meta(
        request,
        title_suffix=titel,
        description=KIEZER_BESCHRIJVING_BIO if bio else KIEZER_BESCHRIJVING,
    )
    url = meta["meta_canonical_url"]
    basis = canonieke_basis(request, tenant)
    jsonld = bloemkiezer_jsonld(
        url=url,
        titel=titel,
        tenant=tenant,
        kruimels=_kennis_kruimels(request, "Bloemkiezer", url),
        keuzes=[
            (
                a.keuze.vraag,
                f"{basis}{reverse('shop-winkel-bloemkiezer-keuze', args=[a.keuze.slug])}",
            )
            for a in adviezen
        ],
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_bloemkiezer.html",
        {
            **_jasje(request),
            **meta,
            "adviezen": adviezen,
            "titel": titel,
            "jsonld": jsonld,
            "artikelen": artikelen_over(tenant, "bloem"),
        },
    )
    return klaar_voor_proxy(request, tenant, antwoord)


def kennis_bloemkiezer_keuze(request: HttpRequest, keuze: str) -> HttpResponse:
    """``/winkel/bloemkiezer/<keuze>/``: het advies met de passende producten en recepten."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        advies = bloemadvies_voor(tenant, keuze)
    except NietGevonden as fout:
        raise Http404 from fout
    k = advies.keuze
    bio = bool(k.vraag_bio) and _bio(tenant, [p for p, _, _ in advies.producten])
    vraag = k.vraag_bio if bio else k.vraag
    # Met bio staat de vraag vooraan in de beschrijving: het advies zelf noemt geen keurmerk.
    beschrijving = f"{vraag} {k.advies} {k.waarom}" if bio else f"{k.advies} {k.waarom}"
    meta = _meta(request, title_suffix=vraag, description=beschrijving[:300])
    url = meta["meta_canonical_url"]
    basis = canonieke_basis(request, tenant)
    kiezer_url = f"{basis}{reverse('shop-winkel-bloemkiezer')}"
    jsonld = bloemadvies_jsonld(
        url=url,
        vraag=vraag,
        advies=k.advies,
        tenant=tenant,
        kruimels=[*_kennis_kruimels(request, "Bloemkiezer", kiezer_url), (k.naam, url)],
        producten=[
            (p.name, f"{basis}{reverse('shop-winkel-product', args=[p.slug])}")
            for p, _, _ in advies.producten
        ],
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_bloemkiezer_keuze.html",
        {
            **_jasje(request),
            **meta,
            "advies": advies,
            "vraag": vraag,
            "keuzes": KEUZES,
            "jsonld": jsonld,
        },
    )
    return klaar_voor_proxy(request, tenant, antwoord)


def bloemkiezer_venster(request: HttpRequest) -> HttpResponse:
    """De inhoud van het bloemkiezer-venster in de webshop (bestel-domein, geen proxy)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        adviezen = bloemadvies(tenant)
    except NietGevonden as fout:
        raise Http404 from fout
    antwoord = render(
        request,
        "webshop/partials/_bloemkiezer_venster.html",
        {"adviezen": adviezen, "winkel_basis": canonieke_basis_voor_tenant(tenant)},
    )
    # Prijzen en straks vertaalde producttekst moeten bij opnieuw openen actueel zijn.
    add_never_cache_headers(antwoord)
    return antwoord


VERKOOP_TITEL = "Waar je ons brood vindt"


def _verkoop_intro(tenant: Tenant) -> str:
    """Eigen introzin uit de BrandKit, anders de standaardzin zonder plaatsnaam."""
    eigen = BrandKit.objects.filter(tenant=tenant).values_list("verkooppunten_intro", flat=True)
    return (eigen.first() or "").strip() or VERKOOP_INTRO


def _horeca(soort: str) -> bool:
    """Winkels en boerderijen verkopen ons brood, horeca zet het op tafel (4 nov)."""
    return soort == "horeca"


def kennis_verkooppunten(request: HttpRequest) -> HttpResponse:
    """``/winkel/verkooppunten/``: winkels, horeca en boerderijen met ons brood (na toestemming)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if doorsturen := doorsturen_naar_publiek(request, tenant):
        return doorsturen
    try:
        punten = verkooppunten(tenant)
    except NietGevonden as fout:
        raise Http404 from fout
    if not punten:
        raise Http404
    meta = _meta(
        request,
        title_suffix=plaatsen_titel(VERKOOP_TITEL, [p.verkooppunt.plaats for p in punten]),
        description=(
            f"Het brood van {tenant.name} ligt bij natuurwinkels en boerderijen en staat op tafel "
            "in restaurants: "
            + ", ".join(f"{p.verkooppunt.naam} in {p.verkooppunt.plaats}" for p in punten[:6])
            + "."
        ),
    )
    url = meta["meta_canonical_url"]
    jsonld = verkooppunten_jsonld(
        punten,
        url=url,
        titel=VERKOOP_TITEL,
        kruimels=_kennis_kruimels(request, "Verkooppunten", url),
    )
    antwoord = render(
        request,
        "webshop/thema/winkel_verkooppunten.html",
        {
            **_jasje(request),
            **meta,
            "groepen": [
                ("Te koop bij", [p for p in punten if not _horeca(p.verkooppunt.soort)]),
                ("Op tafel bij", [p for p in punten if _horeca(p.verkooppunt.soort)]),
            ],
            "titel": VERKOOP_TITEL,
            "intro": _verkoop_intro(tenant),
            "jsonld": jsonld,
        },
    )
    return klaar_voor_proxy(request, tenant, antwoord)
