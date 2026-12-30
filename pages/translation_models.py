"""Vertaalde pagina-, sectie- en itemteksten (COMMIT_33, docs/features/meertaligheid.md).

Elk record hangt met een echte FK aan de bestaande `Page`, `PageSection` of
`PageSectionItem`; paginaopbouw, volgorde en IDs blijven van de NL-bron. Alleen schema,
geen editor: import volgt in COMMIT_37, lezen in COMMIT_43.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.translation_content import CONTENT_FIELDS
from core.translation_models import TranslatedText, translation_constraints

PAGE_TEXT_FIELDS = tuple(CONTENT_FIELDS["page"])
SECTION_TEXT_FIELDS = tuple(CONTENT_FIELDS["page_section"])
ITEM_TEXT_FIELDS = tuple(CONTENT_FIELDS["page_section_item"])


class PageTranslation(TranslatedText):
    """Eén vertaald tekstveld van één pagina in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="page_translations"
    )
    page = models.ForeignKey("pages.Page", on_delete=models.CASCADE, related_name="translations")
    field = models.CharField(max_length=32, choices=[(f, f) for f in PAGE_TEXT_FIELDS])

    class Meta:
        app_label = "pages"
        constraints = [
            models.UniqueConstraint(
                fields=["page", "field", "language"], name="uniq_page_translation"
            ),
            *translation_constraints("page_translation", PAGE_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.page.tenant_id)


class PageSectionTranslation(TranslatedText):
    """Eén vertaald tekstveld van één paginasectie in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="page_section_translations"
    )
    section = models.ForeignKey(
        "pages.PageSection", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in SECTION_TEXT_FIELDS])

    class Meta:
        app_label = "pages"
        constraints = [
            models.UniqueConstraint(
                fields=["section", "field", "language"], name="uniq_page_section_translation"
            ),
            *translation_constraints("page_section_translation", SECTION_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.section.tenant_id)


class PageSectionItemTranslation(TranslatedText):
    """Eén vertaald tekstveld van één sectie-item (kaart, vraag) in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="page_section_item_translations"
    )
    item = models.ForeignKey(
        "pages.PageSectionItem", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in ITEM_TEXT_FIELDS])

    class Meta:
        app_label = "pages"
        constraints = [
            models.UniqueConstraint(
                fields=["item", "field", "language"], name="uniq_page_section_item_translation"
            ),
            *translation_constraints("page_section_item_translation", ITEM_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.item.tenant_id)
