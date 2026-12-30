"""ReconciliationAck: een aansluit-afwijking handmatig als "verklaard" wegzetten.

Eén generiek, tenant-gescoped model dat zowel een drift-boeking (Blok A) als een
onverklaard payout-verschil (Blok B) kan dempen, zonder iets in Moneybird/Mollie te
raken. Bewust geen FK naar orders/payments (dat zou de apps koppelen): de afwijking
wordt aangewezen met een neutrale ``scope`` + string-``key``.

Invariant - verklaard geldt alleen bij ongewijzigd bedrag: we leggen het geaccepteerde
bedrag vast (``accepted_value``); de probleem-telling (latere commits) vergelijkt dat met
het huidige bedrag, zodat een ná het verklaren gewijzigde of verdwenen afwijking opnieuw
gaat melden. Zie ``docs/features/reconciliatie.md`` sectie "Verklaren".
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class AckScope(models.TextChoices):
    """Welke aansluit-controle een ack dempt."""

    DRIFT_INVOICE = "drift_invoice", "Factuur-drift"
    DRIFT_DAILY_REVENUE = "drift_daily_revenue", "Dagomzet-drift"
    # Eindtoets (ADR-0014): een terechte verkoopfactuur die rechtstreeks in Moneybird is
    # gemaakt mag per verschilbedrag verklaard worden (besluit 27 sep).
    DRIFT_VAT_REPORT = "drift_vat_report", "Btw-rapport"
    DRIFT_UNCATEGORIZED = "drift_uncategorized", "Ongecategoriseerde omzet"
    # Eindtoets Exact: per afwijking in totaal te verklaren (koude blik 26 nov 2026).
    DRIFT_EXACT_MONTH = "drift_exact_month", "Eindtoets Exact"
    DRIFT_SNELSTART_MONTH = "drift_snelstart_month", "Eindtoets SnelStart"
    # Teruglezen: de bakker zegt "klopt zo" bij een verwijderde of gewijzigde boeking (keuze
    # eigenaar 26 nov 2026, 1a); key = id van die terugleesrij, een nieuwe rij meldt opnieuw.
    READBACK = "readback", "Teruglezen: klopt zo"
    PAYOUT = "payout", "Uitbetaling"


class ReconciliationAck(models.Model):
    """Eén handmatige "dit klopt - niet meer melden" voor een aansluit-afwijking.

    De afwijking wordt aangewezen met (``scope``, ``key``); ``accepted_value`` legt het
    bedrag vast dat op het moment van verklaren is geaccepteerd. Uniek per
    (``tenant``, ``scope``, ``key``): hoogstens één ack per afwijking.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="reconciliation_acks",
    )
    scope = models.CharField(
        max_length=32,
        choices=AckScope.choices,
        help_text="Welke controle: drift_invoice / drift_daily_revenue / payout.",
    )
    key = models.CharField(
        max_length=128,
        help_text="Het record binnen de scope, bijv. record-id of settlement-id.",
    )
    accepted_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Het bedrag dat op het moment van verklaren is geaccepteerd.",
    )
    reason = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Optionele toelichting van de mens die verklaarde.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reconciliation_acks",
        help_text="Wie verklaarde; SET_NULL zodat de ack een verwijderde gebruiker overleeft.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "scope", "key"],
                name="uniq_recack_tenant_scope_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.tenant.name} - {self.scope}:{self.key} ({self.accepted_value})"
