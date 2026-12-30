"""Dedup-ledger voor de 'dag volgeboekt'-melding aan de bakker (COMMIT_6b)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import models

from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from core.models import Tenant  # noqa: F401


class SlotFullNotification(models.Model):
    """Eén record per (locatie, datum) zodra die dag volgeboekt is gemeld.

    Voorkomt dat de bakker bij elke volgende order opnieuw een mail/alert krijgt:
    de melding gaat eenmalig uit zodra de dag vol raakt.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="slot_full_notifications",
    )
    location = models.ForeignKey(
        "PickupLocation",
        on_delete=models.CASCADE,
        related_name="slot_full_notifications",
    )
    date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        unique_together = [("tenant", "location", "date")]
        indexes = [
            models.Index(fields=["tenant", "location", "date"]),
        ]

    def __str__(self) -> str:
        """Korte weergave: locatie + datum."""
        return f"Volgeboekt: {self.location_id} op {self.date}"
