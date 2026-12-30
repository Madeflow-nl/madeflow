"""Vertaalde openingstijden per ophaallocatie (COMMIT_38, 2026-11-08 "1a").

`opening_hours` is vrije tekst ("Wo+Vr 8-17, Za 8-14") die een buitenlandse klant zonder
vertaling niet leest. Echte FK naar de locatie; de NL-tekst blijft de bron.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.translation_content import CONTENT_FIELDS
from core.translation_models import TranslatedText, translation_constraints

PICKUP_LOCATION_TEXT_FIELDS = tuple(CONTENT_FIELDS["pickup_location"])


class PickupLocationTranslation(TranslatedText):
    """Eén vertaald tekstveld van één ophaallocatie in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="pickup_location_translations"
    )
    location = models.ForeignKey(
        "orders.PickupLocation", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in PICKUP_LOCATION_TEXT_FIELDS])

    class Meta:
        app_label = "orders"
        constraints = [
            models.UniqueConstraint(
                fields=["location", "field", "language"], name="uniq_pickup_location_translation"
            ),
            *translation_constraints("pickup_location_translation", PICKUP_LOCATION_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.location.tenant_id)
