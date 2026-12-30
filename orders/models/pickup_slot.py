"""PickupSlot model: configureerbare tijdsblokken per afhaallocatie."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from core.models import Tenant  # noqa: F401


class PickupSlot(models.Model):
    """Een herhalend afhaal-tijdsblok voor een locatie op een weekdag.

    Aparte tabel (geen JSONField) zodat capaciteit tegen Orders gequeried kan worden
    met COUNT/JOIN. Order verwijst er bewust NIET met een FK naar: ``pickup_time_start``
    op Order is een losse TimeField, want Order is een historisch record dat een
    verwijderd of bewerkt blok moet overleven.
    """

    MONDAY = 1
    TUESDAY = 2
    WEDNESDAY = 3
    THURSDAY = 4
    FRIDAY = 5
    SATURDAY = 6
    SUNDAY = 7

    WEEKDAY_CHOICES = [
        (MONDAY, "Maandag"),
        (TUESDAY, "Dinsdag"),
        (WEDNESDAY, "Woensdag"),
        (THURSDAY, "Donderdag"),
        (FRIDAY, "Vrijdag"),
        (SATURDAY, "Zaterdag"),
        (SUNDAY, "Zondag"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="pickup_slots",
    )
    location = models.ForeignKey(
        "PickupLocation",
        on_delete=models.CASCADE,
        related_name="pickup_slots",
    )
    weekday = models.PositiveSmallIntegerField(
        choices=WEEKDAY_CHOICES,
        help_text="ISO-weekdag (1=Maandag, 7=Zondag).",
    )
    start_time = models.TimeField(help_text="Starttijd van het blok.")
    end_time = models.TimeField(help_text="Eindtijd van het blok.")
    capacity_override = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Overschrijft de capaciteit van locatie/bakkerij voor dit specifieke blok. "
            "Leeg = cascade naar locatie- of bakkerij-default."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["weekday", "start_time"]
        indexes = [
            models.Index(fields=["tenant", "location", "weekday", "start_time"]),
        ]

    def __str__(self) -> str:
        """Return een leesbare blok-aanduiding, bv. 'Maandag 09:00-10:00'."""
        weekday_label = dict(self.WEEKDAY_CHOICES).get(self.weekday, str(self.weekday))
        return f"{weekday_label} {self.start_time:%H:%M}-{self.end_time:%H:%M}"

    def clean(self) -> None:
        """Valideer dat de starttijd voor de eindtijd ligt."""
        super().clean()
        if self.start_time is not None and self.end_time is not None:
            if self.start_time >= self.end_time:
                raise ValidationError({"end_time": "Eindtijd moet na de starttijd liggen."})
