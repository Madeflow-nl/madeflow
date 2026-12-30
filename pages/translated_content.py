"""Vertaalde pagina-inhoud tonen, alleen in het geheugen (COMMIT_43).

Zelfde aanpak als de winkelpagina's (`products/services/translated_content.toon_vertaald`):
geldige vertalingen worden op de instanties gezet, zodat de bestaande templates, meta en
blokken vanzelf dezelfde tekst tonen. Per modelsoort hoogstens één query, nul in het
Nederlands. Per instantie noemt `nl_terugval` welke velden Nederlands blijven. Een instantie
met vertaalde weergave weigert `save()`; ze wordt nooit teruggeschreven.
"""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

from django.utils.translation import gettext

from core.models import Tenant
from core.services.translated_content import resolve_translations, toon_op_instantie
from core.translation_content import CONTENT_FIELDS
from pages.models import (
    Page,
    PageSection,
    PageSectionItem,
    PageSectionItemTranslation,
    PageSectionTranslation,
    PageTranslation,
)

# De systeempagina "assortiment" krijgt bij elke tenant deze titel (`ensure_system_pages`).
# Precies die titel is vaste platformtekst en volgt de taal, zoals "Uitverkocht" (46T004);
# een titel die de bakker zelf koos of zelf vertaalde blijft van de bakker.
STANDAARD_TITEL_ASSORTIMENT = "Assortiment"

# In deze blokken is de kop van een item de naam van een product of categorie: een sleutel
# en een eigennaam (2026-11-08 "1a"), dus nooit vertaald. De uitleg wel.
VASTE_ITEMKOPPEN = frozenset({PageSection.TYPE_NIEUW, PageSection.TYPE_CATEGORIEEN})


def toon_vertaalde_pagina(*, tenant: Tenant, language: str, page: Page) -> None:
    """Titel, meta-omschrijving en vrije inhoud van één pagina in `language`."""
    # audit: geen gebruikersactie - leest alleen.
    texts = resolve_translations(
        tenant=tenant,
        language=language,
        kind="page",
        sources=[page],
        translation_model=PageTranslation,
        relation="page",
    )
    toon_op_instantie(texts, "page", page)


def vertaal_navigatie(*, tenant: Tenant, language: str, pages: list[dict[str, Any]]) -> None:
    """Menutitels (`values()`-rijen met `id` en `title`) in `language`; één query."""
    # audit: geen gebruikersactie - leest alleen.
    leeg = dict.fromkeys(CONTENT_FIELDS["page"], "")
    bronnen = [SimpleNamespace(**{**leeg, "pk": rij["id"], "title": rij["title"]}) for rij in pages]
    texts = resolve_translations(
        tenant=tenant,
        language=language,
        kind="page",
        sources=bronnen,
        translation_model=PageTranslation,
        relation="page",
    )
    for rij in pages:
        tekst = texts[(rij["id"], "title")]
        if tekst.language == "nl" and _is_standaard_assortiment(rij):
            rij["title"] = gettext("Assortiment")
        else:
            rij["title"] = tekst.text


def _is_standaard_assortiment(rij: dict[str, Any]) -> bool:
    """Systeempagina "assortiment" met de ongewijzigde standaardtitel."""
    return (
        bool(rij.get("is_system"))
        and rij.get("slug") == "assortiment"
        and rij["title"] == STANDAARD_TITEL_ASSORTIMENT
    )


def toon_vertaalde_secties(
    *, tenant: Tenant, language: str, secties: Sequence[PageSection]
) -> None:
    """Blokken en hun items in `language`; items moeten vooraf opgehaald zijn."""
    # audit: geen gebruikersactie - leest alleen.
    items: list[PageSectionItem] = [item for sectie in secties for item in sectie.items.all()]
    sectieteksten = resolve_translations(
        tenant=tenant,
        language=language,
        kind="page_section",
        sources=secties,
        translation_model=PageSectionTranslation,
        relation="section",
    )
    itemteksten = resolve_translations(
        tenant=tenant,
        language=language,
        kind="page_section_item",
        sources=items,
        translation_model=PageSectionItemTranslation,
        relation="item",
    )
    for sectie in secties:
        toon_op_instantie(sectieteksten, "page_section", sectie)
        overslaan = ("title",) if sectie.section_type in VASTE_ITEMKOPPEN else ()
        for item in sectie.items.all():
            toon_op_instantie(itemteksten, "page_section_item", item, overslaan)
