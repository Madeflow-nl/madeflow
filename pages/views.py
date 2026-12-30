"""Views voor tenant content pagina's."""

from __future__ import annotations

from typing import Any

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse

from core.models import Tenant
from pages.models import Page


def page_detail(request: HttpRequest, slug: str) -> HttpResponse:
    """Render een content pagina of redirect naar shop voor shop-type pagina's."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404

    try:
        page = Page.objects.get(tenant=tenant, slug=slug)
    except Page.DoesNotExist:
        raise Http404 from None

    if not page.is_active:
        # De pagina heeft bestaan en staat nu uit. Wie hier via Google of een
        # bookmark binnenkomt hoort in de winkel te landen, niet op een
        # foutpagina. Een onbekend adres blijft wel gewoon een 404, anders
        # verdwijnt een typefout in een doorstuur.
        return redirect("shop-home")

    if page.is_doorverwijzing:
        # Deze regel wijst naar een andere site; er is hier niets te tonen.
        raise Http404

    if page.is_landing:
        # De landingspagina woont op /, niet op /<slug>/. Twee adressen voor
        # dezelfde inhoud laat Google gokken welke de echte is, en de bezoeker
        # ziet een adres dat wij zelf nergens gebruiken.
        # Tijdelijk (302) en niet blijvend: een blijvende doorstuur blijft in de
        # browser hangen als de bakker later een andere landingspagina kiest.
        return redirect("shop-home")

    return _render_page(request, page, tenant)


def _render_page(request: HttpRequest, page: Page, tenant: Tenant) -> HttpResponse:
    """Toon een pagina, ongeacht of hij op / of op /<slug>/ is opgevraagd."""
    if page.page_type == Page.TYPE_SHOP:
        # Shop pagina: render de bestaande webshop homepage
        from shop.views.homepage import homepage

        return homepage(request)

    # Content pagina. Welke opmaak, hangt af van de vlag op de tenant: uit is de
    # bestaande webshop-huid, aan is het website-thema. Zo verandert een
    # bestaande site niet ongevraagd van uiterlijk.
    #
    # De meta komt uit dezelfde bron als de rest van de winkel
    # (``shop.seo.build_meta_context``), zodat een contentpagina een canonical
    # krijgt. Zonder die aanroep bouwde deze view zijn context met de hand en
    # had een verhuisde winkel geen enkele canonical-tag.
    #
    # Heet de pagina al precies zoals de bakkerij, dan zou de titel "Winkel
    # Winkel - Winkel" worden. Alleen dan vervalt de suffix. Niet op
    # `is_landing` sturen: `Page` heeft geen apart titelveld, dus dat zou elke
    # bakkerij de titel van haar startpagina afnemen.
    from pages.translated_content import toon_vertaalde_pagina
    from shop.seo import build_meta_context

    # Titel, meta en vrije tekst in de taal van de bezoeker; alleen voor weergave.
    toon_vertaalde_pagina(tenant=tenant, language=request.LANGUAGE_CODE, page=page)
    merk_is_de_titel = page.title.strip().casefold() == tenant.name.strip().casefold()
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix="" if merk_is_de_titel else page.title,
        description=page.meta_description,
    )
    context: dict[str, Any] = {
        **meta,
        "page": page,
        "huidige_slug": page.slug,
    }
    if tenant.website_theme_enabled:
        # Blokken alleen ophalen voor het thema: de oude opmaak kent ze niet en
        # zou de queries voor niets doen.
        from pages.services import (
            heeft_contactblok,
            heeft_heroblok,
            heeft_welkomvideo,
            secties_voor_weergave,
        )

        secties = secties_voor_weergave(page, request.LANGUAGE_CODE)
        context["secties"] = secties
        context["heeft_hero"] = heeft_heroblok(secties)
        context["heeft_welkom_video"] = heeft_welkomvideo(secties)
        if heeft_contactblok(secties):
            from shop.forms import ContactBerichtForm

            context["contact_form"] = ContactBerichtForm(tenant=tenant)
        return render(request, "webshop/thema/page.html", context)
    return render(request, "webshop/page.html", context)


def landing(request: HttpRequest) -> HttpResponse:
    """Toon de startpagina van de bakkerij op /.

    Waarheids-contract: rendert de pagina die als startpagina is aangewezen, op
    het adres dat iedereen gebruikt (/), zonder tussenstap. Heeft de bakker die
    pagina uitgezet, dan opent de winkel bij het assortiment. Een bakkerij die
    nog geen pagina's heeft ingericht, houdt de oude webshop-homepage.

    Hij stuurde eerst door naar /<slug>/. Dan kostte elk bezoek een extra sprong
    en stond de homepage op twee adressen: de sitemap wees naar /, de pagina zelf
    noemde zich /home/, en Google moest raden welke van de twee de echte was.
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404

    from core.hostnames import website_domein

    website = website_domein(tenant)
    on_shop = getattr(request, "urlconf", None) != "shop.urls_website"
    if on_shop:
        from shop.views.checkout import _remember_promo_link

        if _remember_promo_link(request, tenant):
            # Deeplink ?code=X: naar de winkel, niet naar de website (de code staat in de sessie).
            return redirect("shop-products")
    if website and on_shop:
        # De homepage staat op de website (hoofddomein); de winkel op bestellen heeft geen
        # eigen voordeur. Ook het logo (een link naar /) komt zo op de website uit.
        return HttpResponseRedirect(f"https://{website}/")

    startpagina = Page.objects.filter(tenant=tenant, is_landing=True, is_active=True).first()
    if startpagina and not startpagina.is_doorverwijzing:
        return _render_page(request, startpagina, tenant)

    if Page.objects.filter(tenant=tenant).exists():
        from branding.models import BrandKit
        from shop.services import deur as deur_svc
        from shop.services.ontwerpen import heeft_eigen_homepage

        if heeft_eigen_homepage(tenant, BrandKit.load(tenant).website_ontwerp):
            # Maatwerk of een ontwerp heeft een eigen voorpagina: die is de voordeur, ook met
            # menupagina's erbij (docs/features/website-stekkerdoos.md, "Ontwerpen en maatwerk").
            from shop.views.homepage import homepage

            return homepage(request)

        if deur_svc.deuren_voor_bezoeker(request, tenant):
            # Twee deuren aan: ook de kale hoofdpagina begint bij Brood of Meel &
            # bakspullen. Met ?browse=1 kwam de klant in een gemengde winkel zonder deur.
            return redirect("shop-order-landing")
        # De bakker heeft haar startpagina uitgezet. Dan is de winkel zelf de
        # voordeur: wie hier binnenkomt wil brood zien, geen welkomsttekst.
        # ``browse`` slaat de datum-horde over; de afhaaldag wordt gevraagd
        # zodra er iets in het mandje gaat.
        return redirect(f"{reverse('shop-products')}?browse=1")

    # Bakkerij zonder pagina's (nog niets ingericht): de oude webshop-homepage.
    from shop.views.homepage import homepage

    return homepage(request)
