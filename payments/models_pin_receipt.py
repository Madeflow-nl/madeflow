"""De bonnen van een pinbetaling (CCV_8). Eigen module; ``payments/models.py`` re-exporteert."""

from __future__ import annotations

from typing import Any

from django.db import models

from core.managers import TenantQuerySet


class PinReceiptImmutable(Exception):
    """Poging om een bewaarde pinbon te wijzigen of te verwijderen."""


class PinReceiptQuerySet(TenantQuerySet):
    """Bonnen kunnen alleen bijkomen: bulk wijzigen en verwijderen bestaan niet."""

    def update(self, **kwargs: Any) -> int:
        raise PinReceiptImmutable("Een bewaarde pinbon wijzigt nooit.")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise PinReceiptImmutable("Een bewaarde pinbon wordt nooit verwijderd.")


class PinReceipt(models.Model):
    """Wat de aanbieder bij de uitkomst van een pinbetaling teruggaf: de bonnen en de vlaggen.

    Bewaard bij de eerste lezing met een einduitspraak, één keer per betaling, en daarna
    nooit meer gewijzigd: het model weigert wijzigen en verwijderen, en de database weigert
    elke UPDATE (trigger in de migratie). Bonnen verdwijnen alleen als de hele tenant
    wordt gewist. De koppeling met de betaling is, net als bij het logboek, bewust geen
    databaserelatie.

    De teksten bevatten een gemaskeerd kaartnummer: nooit in een log of foutmelding.
    """

    objects = PinReceiptQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        # Geen databaserelatie, om dezelfde reden als bij het pinlogboek: een vorige versie
        # kan een tenant nog wissen zonder dit model te kennen.
        db_constraint=False,
        related_name="pin_receipts",
    )
    payment = models.ForeignKey(
        "payments.Payment",
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="pin_receipts",
        help_text="De pinbetaling; geen databaserelatie, de bon overleeft de betaling.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    provider = models.CharField(max_length=20)
    provider_reference = models.CharField(max_length=64, blank=True, default="")
    terminal_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="De terminal waarop gepind is; hiermee vindt een toestel zijn laatste bon.",
    )
    customer_receipt = models.TextField(blank=True, default="")
    merchant_receipt = models.TextField(blank=True, default="")
    journal_receipt = models.TextField(blank=True, default="")
    e_journal = models.TextField(blank=True, default="")
    print_customer_receipt = models.BooleanField(default=False)
    ask_customer_identification = models.BooleanField(default=False)
    ask_customer_signature = models.BooleanField(default=False)
    ask_merchant_signature = models.BooleanField(default=False)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["payment"], name="one_pin_receipt_per_payment"),
        ]
        indexes = [
            models.Index(fields=["tenant", "terminal_id", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"PinReceipt {self.payment_id} ({self.provider})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise PinReceiptImmutable("Een bewaarde pinbon wijzigt nooit.")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise PinReceiptImmutable("Een bewaarde pinbon wordt nooit verwijderd.")
