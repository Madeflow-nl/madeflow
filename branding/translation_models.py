"""Vertaalde brandingcopy van de winkel (COMMIT_35, docs/features/meertaligheid.md).

Alleen tekstvelden van `BrandKit` die de winkel echt toont; winkelnaam (`app_title`) en
bakkersnaam blijven letterlijk. `about_text` is HTML en gaat door hetzelfde sanitizercontract.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.translation_content import CONTENT_FIELDS
from core.translation_models import TranslatedText, translation_constraints

BRANDKIT_TEXT_FIELDS = tuple(CONTENT_FIELDS["brandkit"])


class BrandKitTranslation(TranslatedText):
    """Eén vertaald brandingtekstveld van de bakkerij in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="brandkit_translations"
    )
    brandkit = models.ForeignKey(
        "branding.BrandKit", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in BRANDKIT_TEXT_FIELDS])

    class Meta:
        app_label = "branding"
        constraints = [
            models.UniqueConstraint(
                fields=["brandkit", "field", "language"], name="uniq_brandkit_translation"
            ),
            *translation_constraints("brandkit_translation", BRANDKIT_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.brandkit.tenant_id)
