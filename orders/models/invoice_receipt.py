"""Een ontvangst op een factuur: elke geldgebeurtenis die MadeFlow zeker weet (COMMIT_12a).

Eén factuur kan meer dan één ontvangst krijgen: betaald, gestorneerd en opnieuw betaald
(keuze eigenaar 30 nov 2026, 1a 2a). Daarom heeft elke gebeurtenis een eigen rij en een eigen
boekstuknummer, in plaats van één nummer per factuur. Het bedrag heeft een teken: een storno
en een terugbetaling op een creditnota zijn negatief.

Bedrag, soort, kenmerk en datum veranderen nooit; alleen het resultaat van het boeken
(``external_id``, ``booked_at``) wordt na het boeken ingevuld, en wat het teruglezen daarna
zag (``readback_state``, ``readback_line_ids``).
"""

from __future__ import annotations

from typing import Any

from django.db import models
from django.utils import timezone

from core.managers import TenantQuerySet

# Eigen reeks in het MadeFlow-dagboek. De dagomzet gebruikt daar het id van de dagomzet-rij;
# die reeks blijft ver onder dit getal, zodat een ontvangst nooit het nummer van een dag krijgt.
RECEIPT_NUMBER_BASE = 90_000_000
RECEIPT_NUMBER_MAX = 99_999_999
# Kastellingen (PLAN_KASLADES 6e): deze basis plus het id van de telling, onder de ontvangsten.
CASH_COUNT_NUMBER_BASE = 80_000_000


class InvoiceReceiptChanged(Exception):
    """Poging om het bedrag, de soort, het kenmerk of de datum van een ontvangst te wijzigen."""


class InvoiceReceipt(models.Model):
    """Een ontvangst, storno of terugbetaling op een factuur, zoals MadeFlow hem zag."""

    objects = TenantQuerySet.as_manager()

    KIND_PAYMENT = "payment"
    KIND_CHARGEBACK = "chargeback"
    KIND_REFUND = "refund"
    KIND_CHOICES = [
        (KIND_PAYMENT, "Betaling"),
        (KIND_CHARGEBACK, "Storno"),
        (KIND_REFUND, "Terugbetaling"),
    ]

    GROUP_MOLLIE = "mollie"
    GROUP_BITCOIN = "bitcoin"
    GROUP_CONTANT = "contant"  # aan de kassa; uit een andere kassalade: "contant@<la>"
    GROUP_PIN = "pin"
    GROUP_CHOICES = [
        (GROUP_MOLLIE, "Online"),
        (GROUP_BITCOIN, "Bitcoin"),
        (GROUP_CONTANT, "Contant"),
        (GROUP_PIN, "Pin"),
    ]

    _FIXED = ("tenant_id", "invoice_id", "kind", "source_ref", "group", "amount", "money_date")

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="invoice_receipts"
    )
    invoice = models.ForeignKey("orders.Invoice", on_delete=models.CASCADE, related_name="receipts")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    source_ref = models.CharField(
        max_length=100,
        help_text="Kenmerk bij de betaalaanbieder; een storno draagt het kenmerk van de betaling.",
    )
    group = models.CharField(max_length=20, choices=GROUP_CHOICES)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    money_date = models.DateField(help_text="Dag waarop het geld binnenkwam of terugging.")
    provider = models.CharField(max_length=20, help_text="Het pakket bij het vastleggen.")
    external_id = models.CharField(max_length=64, blank=True, default="")
    booked_at = models.DateTimeField(null=True, blank=True)
    # Teruglezen (nachtketen): de regel-id's in het pakket en wat MadeFlow daar laatst zag.
    READ_OK = "ok"
    READ_GONE = "gone"
    READ_CHANGED = "changed"
    administration = models.CharField(
        max_length=20, blank=True, default="", help_text="Administratie waarin hij geboekt is."
    )
    readback_state = models.CharField(max_length=10, blank=True, default="")
    readback_line_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["invoice_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "kind", "source_ref"], name="invoice_receipt_unique_source"
            )
        ]

    def __str__(self) -> str:
        return f"Ontvangst {self.pk} ({self.kind}, {self.amount})"

    @property
    def entry_number(self) -> int:
        """Het boekstuknummer in het MadeFlow-dagboek; vast zolang de rij bestaat."""
        if self.pk is None:
            raise ValueError("Een ontvangst krijgt pas een nummer na het vastleggen.")
        return RECEIPT_NUMBER_BASE + int(self.pk)

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            stored = type(self).objects.filter(pk=self.pk).values(*self._FIXED).first()
            if stored and any(stored[f] != getattr(self, f) for f in self._FIXED):
                raise InvoiceReceiptChanged("Een vastgelegde ontvangst verandert nooit.")
        super().save(*args, **kwargs)

    def mark_booked(self, external_id: str, administration: str = "") -> None:
        """Leg vast dat het pakket de ontvangst heeft (alleen het resultaat, nooit het bedrag)."""
        self.external_id = external_id
        self.administration = administration
        self.booked_at = timezone.now()
        self.save(update_fields=["external_id", "administration", "booked_at"])
