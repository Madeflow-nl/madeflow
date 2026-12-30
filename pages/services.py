"""Services voor de Pages app."""

from __future__ import annotations

import html
import re
from typing import Any

from django.db.models import F
from django.utils.html import linebreaks, strip_tags

from core.models import Tenant
from pages.models import Page, PageSection
from pages.translated_content import STANDAARD_TITEL_ASSORTIMENT


def ensure_system_pages(tenant: Tenant) -> None:
    """Maak Homepage en Assortiment systeempagina's aan als ze nog niet bestaan.

    Idempotent: veilig om meerdere keren aan te roepen.
    """
    system_pages: list[dict[str, object]] = [
        {
            "slug": "home",
            "defaults": {
                "title": "Homepage",
                "page_type": Page.TYPE_SHOP,
                "is_landing": True,
                "is_system": True,
                "is_active": True,
                "show_in_nav": False,
                "nav_order": 0,
            },
        },
        {
            "slug": "assortiment",
            "defaults": {
                "title": STANDAARD_TITEL_ASSORTIMENT,
                "page_type": Page.TYPE_CONTENT,
                "content": "",
                "is_system": True,
                "is_active": True,
                "show_in_nav": True,
                "nav_order": 1,
            },
        },
    ]

    for page_def in system_pages:
        page, created = Page.objects.get_or_create(
            tenant=tenant,
            slug=page_def["slug"],
            defaults=page_def["defaults"],  # type: ignore[arg-type]
        )
        if not created and not page.is_system:
            page.is_system = True
            page.save(update_fields=["is_system"])

    # Schuif bestaande custom pages op als hun nav_order conflicteert
    # met de systeempagina's (0 en 1).
    Page.objects.filter(
        tenant=tenant,
        is_system=False,
        nav_order__lte=1,
    ).update(nav_order=F("nav_order") + 2)


# Tags waaraan we zien dat er al opmaak in de tekst zit. Dan is het geen los
# getypte tekst meer en laten we hem staan zoals hij is.
_OPMAAK_TAGS = re.compile(r"<\s*(p|h[1-6]|ul|ol|li|blockquote|div|table|br)\b", re.IGNORECASE)


def tekst_naar_html(waarde: str) -> str:
    """Maak van los getypte tekst alinea's, en laat bestaande opmaak met rust.

    Waarheids-contract: tekst zonder opmaak-tags wordt omgezet naar alinea's,
    waarbij een lege regel een nieuwe alinea begint en een enkele regelovergang
    een afbreking. Tekens als < en & worden daarbij onschadelijk gemaakt, dus
    wat een bakker typt kan nooit als opmaak gaan werken. Staat er al opmaak in
    (bijvoorbeeld tekst die uit de oude vrije-HTML-velden komt), dan blijft die
    ongewijzigd; de sanitizer erachter blijft in beide gevallen de grens.

    Reden: de bakker beheert haar eigen site en hoort geen tags te typen. Zonder
    deze stap staat er letterlijk "<p>" in haar tekstvak.
    """
    if not waarde.strip():
        return ""
    if _OPMAAK_TAGS.search(waarde):
        return waarde
    # autoescape=True is hier het verschil tussen de belofte en de werkelijkheid:
    # zonder die vlag laat linebreaks getypte tags staan, en dan hangt alles af
    # van de sanitizer erachter.
    return str(linebreaks(waarde, autoescape=True))


def secties_voor_weergave(page: Page, taal: str = "nl") -> list[dict[str, Any]]:
    """De blokken van een pagina, klaar om te tonen.

    Waarheids-contract: geeft alleen actieve blokken terug, op volgorde, elk met
    de gegevens die het template nodig heeft. Blokken die MadeFlow zelf vult
    (producten, locaties, recensies, agenda) krijgen die inhoud hier mee; staat die
    inhoud er niet, dan valt het blok weg in plaats van als lege kop te blijven
    staan. Een pagina zonder blokken levert een lege lijst, en de aanroeper valt
    dan terug op de oude vrije tekst.

    De inhoud komt uit dezelfde bron als de homepage, zodat prijzen,
    openingstijden en recensies niet op twee plekken uit elkaar kunnen lopen.

    Teksten van blokken en items staan in `taal` (alleen in het geheugen, met
    NL-terugval; `pages/translated_content.py`). Items komen in één query mee.
    """
    # Lokale import: shop leunt op pages voor de landing-redirect.
    from pages.translated_content import toon_vertaalde_secties
    from shop.services.homepage_service import (
        get_featured_products,
        get_google_reviews_for_display,
    )

    tenant = page.tenant
    blokken: list[dict[str, Any]] = []
    secties = list(
        PageSection.objects.for_tenant(tenant)
        .filter(page=page, is_active=True)
        .prefetch_related("items")
    )
    toon_vertaalde_secties(tenant=tenant, language=taal, secties=secties)

    for sectie in secties:
        blok: dict[str, Any] = {"sectie": sectie, "type": sectie.section_type}

        if sectie.section_type == PageSection.TYPE_PRODUCTEN:
            producten = get_featured_products(tenant)
            if not producten:
                continue
            from products.services.translated_content import toon_vertaald

            toon_vertaald(tenant=tenant, language=taal, products=producten)
            blok["producten"] = producten

        elif sectie.section_type == PageSection.TYPE_LOCATIES:
            from orders.models import PickupLocation

            locaties = list(
                PickupLocation.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
            )
            if not locaties:
                continue
            from shop.services.translated_content import toon_vertaalde_instructies

            toon_vertaalde_instructies(tenant=tenant, language=taal, locations=locaties)
            blok["locaties"] = locaties

        elif sectie.section_type in PageSection.ITEM_TYPES:
            items = list(sectie.items.all())
            if not items:
                # Een rij zonder kaarten of een lijst zonder vragen is een lege
                # kop; die laten we net zo weg als een leeg zelfvullend blok.
                continue
            blok["items"] = items

        elif sectie.section_type == PageSection.TYPE_AGENDA:
            if not tenant.website_agenda_enabled:
                # Schakelaar uit = de agenda bestaat niet, ook niet als blok op een pagina.
                continue
            from django.utils import timezone

            from website_agenda.models import AgendaItem

            vandaag = timezone.localdate()
            komend = list(
                AgendaItem.objects.filter(
                    tenant=tenant, is_published=True, date__gte=vandaag
                ).order_by("date")
            )
            if not komend:
                continue
            blok["agenda"] = komend

        elif sectie.section_type == PageSection.TYPE_NIEUW:
            from pages.services_winkel import nieuwe_producten

            namen = [item.title for item in sectie.items.all()]
            nieuw = nieuwe_producten(tenant, namen=namen)
            if not nieuw:
                continue
            blok["producten"] = nieuw

        elif sectie.section_type == PageSection.TYPE_CATEGORIEEN:
            from shop.services.winkelweergave import categorie_tegels

            # De tegels linken naar ?categorie=, en dat kent alleen de rijenweergave; bij het
            # raster zouden ze allemaal op het hele assortiment landen.
            if tenant.winkel_weergave != "rijen":
                continue
            tegels = gekozen_tegels(categorie_tegels(tenant), list(sectie.items.all()))
            if not tegels:
                continue
            blok["tegels"] = tegels

        elif sectie.section_type == PageSection.TYPE_RECENSIES:
            if not tenant.google_place_id:
                continue
            recensies = get_google_reviews_for_display(tenant.google_place_id, tenant_id=tenant.pk)
            if not recensies["reviews"]:
                continue
            blok["recensies"] = recensies["reviews"]
            blok["score"] = recensies["review_score"]
            blok["aantal"] = recensies["review_count"]

        blokken.append(blok)

    return blokken


MAX_TEGELS = 4


def gekozen_tegels(tegels: list[dict[str, str]], items: list[Any]) -> list[dict[str, str]]:
    """De categorietegels die het blok toont, met de uitleg van de bakker erbij.

    Contract: zonder items de eerste vier categorieën op volgorde, zonder uitleg. Met items
    precies de categorieën die de bakker noemde, in haar volgorde: de kop van een item is de
    naam (of slug) van een categorie, hoofdletters maken niet uit, en de tekst wordt de uitleg.
    Een item dat geen categorie (meer) vindt, valt weg; liever een tegel minder dan een tegel
    die nergens heen gaat.
    """
    if not items:
        return [{**tegel, "uitleg": ""} for tegel in tegels[:MAX_TEGELS]]
    op_naam: dict[str, dict[str, str]] = {}
    for tegel in tegels:
        op_naam.setdefault(tegel["name"].strip().lower(), tegel)
        op_naam.setdefault(tegel["slug"].strip().lower(), tegel)
    gekozen: list[dict[str, str]] = []
    for item in items:
        gevonden = op_naam.get(item.title.strip().lower())
        if gevonden is None or any(g["slug"] == gevonden["slug"] for g in gekozen):
            continue
        gekozen.append({**gevonden, "uitleg": html.unescape(strip_tags(item.body)).strip()})
    return gekozen


def heeft_contactblok(blokken: list[dict[str, Any]]) -> bool:
    """True als er een contactblok tussen staat, en er dus een formulier nodig is."""
    return any(blok["type"] == PageSection.TYPE_CONTACT for blok in blokken)


def heeft_heroblok(blokken: list[dict[str, Any]]) -> bool:
    """True als het eerste blok een openingsbeeld of welkomblok is, dat de paginatitel draagt.

    Alleen het eerste blok telt: een hero halverwege de pagina is geen
    openingsbeeld, en dan hoort de titel gewoon bovenaan te staan.
    """
    return bool(blokken) and blokken[0]["type"] in (PageSection.TYPE_HERO, PageSection.TYPE_WELKOM)


def heeft_welkomvideo(blokken: list[dict[str, Any]]) -> bool:
    """True als er een welkomblok met filmpje (en portret) op de pagina staat.

    Alleen dan laadt de pagina het script voor het bolletje; zonder filmpje is het een
    gewoon portret en hoort er geen JavaScript bij.
    """
    return any(
        blok["type"] == PageSection.TYPE_WELKOM and blok["sectie"].video and blok["sectie"].portret
        for blok in blokken
    )
