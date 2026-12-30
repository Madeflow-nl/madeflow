"""Gecontroleerde pagina-, sectie- en itemvertalingen toepassen (COMMIT_37).

Typed adapters op de gedeelde kern `core/services/translation_import.py`. Schrijft alleen
vertaalrecords; `importeer_paginablokken` wordt bewust niet gebruikt, want die vervangt
secties. Paginaopbouw, volgorde en IDs blijven van de NL-bron.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from core.models import Tenant
from core.services.translation_import import (
    ImportAdapter,
    ImportResult,
    TranslationImportItem,
    apply_translations,
)
from pages.models import (
    Page,
    PageSection,
    PageSectionItem,
    PageSectionItemTranslation,
    PageSectionTranslation,
    PageTranslation,
)

PAGE_ADAPTERS = {
    "page": ImportAdapter(
        "page", lambda tenant: Page.objects.for_tenant(tenant), PageTranslation, "page"
    ),
    "page_section": ImportAdapter(
        "page_section",
        lambda tenant: PageSection.objects.for_tenant(tenant),
        PageSectionTranslation,
        "section",
    ),
    "page_section_item": ImportAdapter(
        "page_section_item",
        lambda tenant: PageSectionItem.objects.for_tenant(tenant),
        PageSectionItemTranslation,
        "item",
    ),
}


def import_page_translations(
    *,
    tenant: Tenant,
    actor: Any,
    items: Sequence[TranslationImportItem],
    dry_run: bool = True,
) -> ImportResult:
    """Pas pagina-, sectie- en itemvertalingen toe; zie `apply_translations`."""
    return apply_translations(
        tenant=tenant, actor=actor, items=items, adapters=PAGE_ADAPTERS, dry_run=dry_run
    )
