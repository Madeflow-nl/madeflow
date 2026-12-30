"""AccountingDriftFinding: de laatste drift-uitkomst per gecontroleerd record.

De drift-controleur (``orders/services/accounting_drift.py``) rekent per run
in-memory (``RecordDrift``); dit model bewaart per (tenant, record_type, record_id)
de laatste uitkomst, zodat het scherm en de verklaar-knop een anker hebben. De
nachtrun upsert per record (COMMIT_3); deze commit definieert alleen het model.

Tenant-scoping verplicht via ``for_tenant``. Geen ack-velden hier: de ack leeft in
``core.models.ReconciliationAck``. Zie ``docs/features/reconciliatie.md``.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class RecordType(models.TextChoices):
    """Welk soort record de drift-controle terugleest."""

    DAILY_REVENUE = "daily_revenue", "Dagomzet"
    INVOICE = "invoice", "Factuur"
    # Eindtoets per maand (ADR-0014); record_id = YYYYMM.
    VAT_REPORT = "vat_report", "Btw-rapport"
    UNCATEGORIZED = "uncategorized", "Ongecategoriseerde omzet"
    # Eindtoets per maand voor Exact (PLAN_EXACT_KOPPELING 17b); record_id = YYYYMM.
    EXACT_MONTH = "exact_month", "Eindtoets Exact"
    # Eindtoets per maand voor SnelStart (PLAN_SNELSTART_PDF_EN_TERUGLEZEN); record_id = YYYYMM.
    SNELSTART_MONTH = "snelstart_month", "Eindtoets SnelStart"


# Soorten die als "verklaard" weggezet mogen worden, per verschilbedrag. Sinds 27 sep ook
# de eindtoets: een terechte factuur die rechtstreeks in Moneybird is gemaakt (bewuste keuze).
ACKABLE_RECORD_TYPES: tuple[str, ...] = (
    RecordType.DAILY_REVENUE,
    RecordType.INVOICE,
    RecordType.VAT_REPORT,
    RecordType.UNCATEGORIZED,
    RecordType.EXACT_MONTH,
    RecordType.SNELSTART_MONTH,
)


class DriftStatus(models.TextChoices):
    """Uitkomst van de teruglees-vergelijking (spiegelt de service-statussen)."""

    OK = "ok", "Sluit aan"
    AMOUNT_MISMATCH = "amount_mismatch", "Bedrag wijkt af"
    MISSING = "missing", "Boeking niet gevonden"
    UNCHECKED = "unchecked", "Niet gecontroleerd"


class AccountingDriftFinding(models.Model):
    """De laatst vastgestelde drift-uitkomst voor één record (dagomzet of factuur).

    Uniek per (``tenant``, ``record_type``, ``record_id``): de nachtrun overschrijft
    de bestaande rij (upsert), zodat er nooit een stapel historische findings groeit.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="accounting_drift_findings",
    )
    record_type = models.CharField(max_length=20, choices=RecordType.choices)
    record_id = models.PositiveIntegerField(
        help_text="PK van het bron-record (DailyRevenue of Invoice) binnen de tenant.",
    )
    record_date = models.DateField(
        help_text="Datum van het record (dagomzet-dag of factuurdatum).",
    )
    label = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Bakker-leesbare identificatie, bijv. 'dagomzet 01-05-2026'.",
    )
    status = models.CharField(max_length=20, choices=DriftStatus.choices)
    expected_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Wat MadeFlow verwachtte (lokaal vastgelegd bedrag).",
    )
    booked_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Wat in de boekhouding stond bij de teruglees-controle.",
    )
    detail = models.TextField(
        blank=True,
        default="",
        help_text="Toelichting bij de uitkomst, bijv. 'Geboekt X, verwacht Y.'.",
    )
    checked_at = models.DateTimeField(
        help_text="Run-tijd waarop deze uitkomst is vastgesteld.",
    )

    class Meta:
        ordering = ["-record_date"]
        indexes = [
            models.Index(fields=["tenant", "status"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "record_type", "record_id"],
                name="uniq_driftfinding_tenant_record",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.tenant.name} - {self.record_type}#{self.record_id} ({self.status})"
