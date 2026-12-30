"""Het logboek van de pinpoging (ADR-0020). Hoort bij de payments-app; ``payments.models``
re-exporteert het model zodat ``from payments.models import PinAttemptEvent`` werkt."""

from __future__ import annotations

from typing import Any

from django.db import models

from core.managers import TenantQuerySet


class PinAttemptEventImmutable(Exception):
    """Poging om een regel in het pinlogboek te wijzigen of te verwijderen."""


class PinAttemptEventQuerySet(TenantQuerySet):
    """Het logboek kan alleen groeien: bulk wijzigen en verwijderen bestaan niet."""

    def update(self, **kwargs: Any) -> int:
        raise PinAttemptEventImmutable("Een logboekregel van een pinpoging wijzigt nooit.")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise PinAttemptEventImmutable("Een logboekregel van een pinpoging wordt nooit verwijderd.")


class PinAttemptEvent(models.Model):
    """Eén regel in het logboek van een pinpoging (ADR-0020, regel 5).

    Legt vast wat er wanneer met een pinpoging gebeurde en wat de aanbieder zei, zodat
    dat bij een geschil terug te lezen is. Alleen toevoegen: het model weigert wijzigen
    en verwijderen, en de database weigert elke UPDATE (trigger in de migratie). Regels
    verdwijnen alleen als de hele tenant wordt gewist.

    Geen kaart-, klant- of ruwe antwoordgegevens: alleen toestanden, de uitspraak, de
    bron en het kenmerk van de aanbieder. De koppeling met de betaling is bewust geen
    databaserelatie, zodat het logboek blijft staan als een verlaten betaling wordt
    opgeruimd.
    """

    objects = PinAttemptEventQuerySet.as_manager()

    KIND_TRANSITION = "transition"
    KIND_SET_ASIDE = "set_aside"
    KIND_STOP_REFUSED = "stop_refused"
    KIND_CHOICES = [
        (KIND_TRANSITION, "Overgang"),
        (KIND_SET_ASIDE, "Opzij gezet"),
        (KIND_STOP_REFUSED, "Intrekken geweigerd"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        # Geen databaserelatie: draait na een mislukte uitrol de vorige versie weer, dan kan
        # die een tenant nog wissen zonder dit model te kennen. Django ruimt de regels zelf
        # op bij het wissen van een tenant (CASCADE in de collector).
        db_constraint=False,
        related_name="pin_attempt_events",
    )
    payment = models.ForeignKey(
        "payments.Payment",
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="pin_events",
        help_text="De pinpoging; geen databaserelatie, het logboek overleeft de betaling.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    source = models.CharField(
        max_length=20,
        help_text="Waar de gebeurtenis vandaan kwam: start, poll, webhook, stop, cleanup, cashier.",
    )
    from_state = models.CharField(max_length=20, blank=True, default="")
    to_state = models.CharField(max_length=20, blank=True, default="")
    verdict = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="De uitspraak van de aanbieder, als die er was.",
    )
    provider = models.CharField(max_length=20, blank=True, default="")
    provider_reference = models.CharField(max_length=64, blank=True, default="")
    unexpected = models.BooleanField(
        default=False,
        help_text="Overgang die niet in de tabel van toegestane overgangen staat.",
    )
    detail = models.JSONField(
        default=dict,
        blank=True,
        help_text="Statuswoord en foutcode van de aanbieder. Nooit kaart- of klantgegevens.",
    )

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [
            models.Index(fields=["payment", "created_at"]),
            models.Index(fields=["tenant", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"PinAttemptEvent {self.payment_id}: {self.from_state or '-'} -> {self.to_state or self.kind}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise PinAttemptEventImmutable("Een logboekregel van een pinpoging wijzigt nooit.")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise PinAttemptEventImmutable("Een logboekregel van een pinpoging wordt nooit verwijderd.")
