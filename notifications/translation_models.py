"""Vertaalde eigen verzendmailteksten (COMMIT_35, docs/features/meertaligheid.md).

Alleen onderwerp en tekst van de eigen "ingepakt"- en "onderweg"-mail; de ondertekening is
een naam en blijft letterlijk. Net als de NL-tekst wordt een vertaling nooit als template
uitgevoerd: alleen de vaste invulvelden uit `verzendmail_tekst.INVULVELDEN` zijn toegestaan.
Een lege NL-tekst betekent onze standaardtekst; die komt uit de catalogus, niet hieruit.
"""

from __future__ import annotations

from typing import Any

from django.db import models

from core.managers import TenantQuerySet
from core.translation_content import CONTENT_FIELDS
from core.translation_models import TranslatedText, translation_constraints
from notifications.services.verzendmail_tekst import onbekende_invulvelden

VERZENDMAIL_TEXT_FIELDS = tuple(CONTENT_FIELDS["verzendmails"])


class VerzendmailsTranslation(TranslatedText):
    """Eén vertaald onderwerp of tekst van een eigen verzendmail in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="verzendmail_translations"
    )
    verzendmails = models.ForeignKey(
        "notifications.Verzendmails", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in VERZENDMAIL_TEXT_FIELDS])

    class Meta:
        app_label = "notifications"
        constraints = [
            models.UniqueConstraint(
                fields=["verzendmails", "field", "language"], name="uniq_verzendmail_translation"
            ),
            *translation_constraints("verzendmail_translation", VERZENDMAIL_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.verzendmails.tenant_id)

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fail-closed: een onbekend invulveld zou letterlijk in de klantmail belanden."""
        if onbekende_invulvelden(self.text):
            raise ValueError("Onbekend invulveld in vertaalde verzendmail.")
        super().save(*args, **kwargs)
