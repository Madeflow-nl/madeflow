"""AccountingConfig, AccountingSyncLog, and DailyRevenue models."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import models
from django.utils import timezone

from core.managers import TenantQuerySet
from core.model_fields import EncryptedCharField

if TYPE_CHECKING:
    from core.models import Tenant  # noqa: F401


class ExactTokenChain(models.Model):
    """Tokenketen van Exact Online: hoort bij de app plus de Exact-gebruiker, niet bij een tenant.

    Exact geeft per gebruiker één geldige refresh-token uit; een tweede autorisatie maakt de
    eerste ongeldig. Koppelt dezelfde Exact-gebruiker meerdere zaken, dan delen hun
    ``AccountingConfig``-rijen deze ene keten. Lezen en schrijven alleen via
    ``orders.services.exact_token_chain``.
    """

    exact_user_id = models.CharField(max_length=64, unique=True)
    tokens = models.JSONField(
        default=dict,
        blank=True,
        help_text="access_token en refresh_token, Fernet-versleuteld (enc::-prefix).",
    )
    obtained_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Exact-tokenketen {self.pk}"


class AccountingConfig(models.Model):
    """Boekhoudkoppeling configuratie per tenant.

    OneToOne naar Tenant zodat accounting config gescheiden blijft van Tenant model.
    Twee gates voor sync: tenant.accounting_enabled (MadeFlow) EN config.is_active (bakker).
    Daarboven ``approval_pending``: gekoppeld door de boekhouder, wacht op de eigenaar.
    """

    objects = TenantQuerySet.as_manager()

    PROVIDER_CHOICES = [
        ("moneybird", "Moneybird"),
        ("exact", "Exact Online"),
        ("snelstart", "SnelStart"),
    ]

    SYNC_FREQUENCY_CHOICES = [
        ("per_invoice", "Direct na elke factuur"),
        ("daily", "Dagelijks"),
        ("weekly", "Wekelijks"),
        ("monthly", "Maandelijks"),
        ("off", "Uit (alleen handmatig)"),
    ]

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.PROTECT,
        related_name="accounting_config",
    )
    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES)
    is_active = models.BooleanField(
        default=False,
        help_text="Bakker heeft sync aanstaan. Beide gates (accounting_enabled + is_active) moeten True zijn.",
    )
    approval_pending = models.BooleanField(
        default=False,
        help_text=(
            "Gekoppeld door de boekhouder en nog niet bevestigd door de eigenaar: er gaat niets "
            "naar het pakket (PLAN_BOEKHOUDWIZARD V6). Lezen mag, schrijven weigert."
        ),
    )
    auto_book_invoices = models.BooleanField(
        default=True,
        help_text=(
            "Alleen Moneybird. Gesyncte facturen automatisch 'open' boeken (zonder e-mail), "
            "zodat Moneybird betalingen kan afletteren. Uit: de bakker boekt facturen zelf."
        ),
    )
    webhook_token = EncryptedCharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Moneybird paid-webhook-token voor verificatie van inkomende webhooks. "
            "Wordt gezet bij OAuth-koppelen; leeg = nog geen registratie."
        ),
    )
    books_from = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Startdatum van deze koppeling: boekingen met een boekdatum ervoor gaan niet naar "
            "dit pakket. Altijd de 1e van een maand. Leeg = geen ondergrens."
        ),
    )
    exact_token_chain = models.ForeignKey(
        ExactTokenChain,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="configs",
        help_text="Alleen Exact Online: de gedeelde tokenketen van de koppelende Exact-gebruiker.",
    )
    credentials = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "OAuth tokens, API keys, BTW-mapping cache. Secrets (access/refresh/"
            "bearer-token, primary/client-key) zijn Fernet-versleuteld via "
            "orders.services.accounting_credentials (enc::-prefix); niet-secrets plat."
        ),
    )
    sync_frequency = models.CharField(
        max_length=20,
        choices=SYNC_FREQUENCY_CHOICES,
        default="per_invoice",
        help_text="Hoe vaak facturen automatisch naar het boekhoudpakket worden gestuurd.",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    list_from = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Ingangsdatum van de boekingenlijst (ADR-0021): een dagomzet of correctie met een "
            "boekdatum vanaf deze dag krijgt een regel. Leeg: de lijst doet niets."
        ),
    )
    tellingen_vanaf = models.DateTimeField(
        default=timezone.now,
        help_text=(
            "Kastellingen vanaf dit moment gaan als afdracht en kasverschil naar het pakket "
            "(PLAN_KASLADES, keuze 3a: nooit met terugwerkende kracht). Gezet bij het aanmaken "
            "van de koppeling; voor bestaande koppelingen het moment van de migratie."
        ),
    )
    list_chain_ran_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de nachtketen van de boekingenlijst voor het laatst is afgemaakt.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Accounting Config"
        verbose_name_plural = "Accounting Configs"

    def __str__(self) -> str:
        return f"{self.tenant.name} - {self.get_provider_display()} ({'actief' if self.is_active else 'inactief'})"


class AccountingSyncLog(models.Model):
    """Audit log voor elke sync-poging naar extern boekhoudpakket."""

    RECORD_TYPE_CHOICES = [
        ("invoice", "Factuur"),
        ("daily_revenue", "Dagomzet"),
    ]

    invoice = models.ForeignKey(
        "Invoice",
        on_delete=models.CASCADE,
        related_name="sync_logs",
        null=True,
        blank=True,
    )
    daily_revenue = models.ForeignKey(
        "DailyRevenue",
        on_delete=models.CASCADE,
        related_name="sync_logs",
        null=True,
        blank=True,
    )
    record_type = models.CharField(
        max_length=20,
        choices=RECORD_TYPE_CHOICES,
        default="invoice",
        help_text="Type record: invoice of daily_revenue.",
    )
    timestamp = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, help_text="pending/synced/failed")
    error_message = models.TextField(blank=True, default="")
    provider = models.CharField(max_length=20)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["invoice", "-timestamp"]),
        ]

    def __str__(self) -> str:
        if self.record_type == "daily_revenue" and self.daily_revenue:
            return f"Dagomzet {self.daily_revenue.date} - {self.status} ({self.provider})"
        if self.invoice:
            return f"{self.invoice.invoice_number} - {self.status} ({self.provider})"
        return f"{self.record_type} - {self.status} ({self.provider})"


class DailyRevenueDocumentType(models.TextChoices):
    """Soort document dat een dagomzet-record in het boekhoudpakket is (ADR-0014)."""

    JOURNAL = "journal", "Memoriaal"
    EXTERNAL_INVOICE = "external_invoice", "Externe verkoopfactuur"


class DailyRevenue(models.Model):
    """Dagomzet-boeking: verzamelde omzet per dag per locatie.

    Alle niet-gefactureerde bestellingen (iDEAL, contant/pin, toonbank)
    worden per dag per locatie opgeteld tot een verzamelboeking.
    Correctie-boekingen (is_correction=True): negatief bij annulering/
    factuur-na-boeking, positief bij een na-komende order op een al-geboekte dag.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.PROTECT,
        related_name="daily_revenues",
    )
    date = models.DateField()
    location = models.ForeignKey(
        "orders.PickupLocation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="daily_revenues",
    )
    is_correction = models.BooleanField(default=False)
    correction_order = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="daily_revenue_corrections",
        help_text="De geannuleerde order die deze correctie triggerde.",
    )
    order_count = models.IntegerField(default=0)

    # --- Totalen ---
    total_excl_vat = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    total_vat = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    total_incl_vat = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    lines_excl_vat = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text=(
            "Som van de regelbedragen excl. btw, met teken. Telt op over dagomzet en "
            "correcties; in de incl-stand kan total_excl_vat er afrondingscenten naast "
            "liggen (grondslag = betaald min btw). Basis voor upsell-guard en integriteit."
        ),
    )
    incl_grondslag_betaald = models.BooleanField(
        default=True,
        help_text=(
            "Rekenwijze van de boeking. Waar: in de incl-stand is de grondslag betaald min "
            "btw (PLAN_DAGOMZET_CENT). Onwaar: boeking van daarvoor, grondslag = regelsom. "
            "Een terugboeking volgt de rekenwijze van de boeking die ze terugdraait."
        ),
    )

    # --- Breakdowns (JSON) ---
    category_breakdown = models.JSONField(
        default=list,
        blank=True,
        help_text='[{"ledger_category": "8001", "category_name": "Brood", "excl_vat": "100.00", "tax": "9.00"}]',
    )
    vat_breakdown = models.JSONField(
        default=list,
        blank=True,
        help_text='[{"rate": "9.00", "base": "100.00", "amount": "9.00"}]',
    )
    payment_breakdown = models.JSONField(
        default=list,
        blank=True,
        help_text='[{"method": "mollie", "amount": "109.00"}]',
    )
    booking_date = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Boekdatum in de boekhouding als die afwijkt van de omzetdag: een correctie "
            "boekt op de dag dat ze ontstaat (ADR-0014). Leeg = de omzetdag (date)."
        ),
    )
    accounting_document_type = models.CharField(
        max_length=20,
        choices=DailyRevenueDocumentType.choices,
        default=DailyRevenueDocumentType.JOURNAL,
        help_text="Memoriaal of externe verkoopfactuur; drift en correcties kiezen hun pad hierop.",
    )
    # --- Betalingen op de externe factuur (los spoor van de sync-status, ADR-0014) ---
    accounting_payment_status = models.CharField(
        max_length=20,
        default="skipped",
        db_index=True,
        help_text="Betalingen op de externe factuur: skipped/pending/synced/failed/failed_permanent.",
    )
    accounting_payment_synced_at = models.DateTimeField(null=True, blank=True)
    accounting_payment_external_ids = models.JSONField(
        default=dict,
        blank=True,
        help_text='Per betaalmethode het Moneybird-betaling-id: {"contant": "123", "mollie": "456"}.',
    )
    accounting_payment_attempts = models.PositiveIntegerField(
        default=0,
        help_text="Aantal betaal-pogingen. Na 5 wordt de status failed_permanent.",
    )
    accounting_sent_vat = models.JSONField(
        default=dict,
        blank=True,
        help_text="Momentopname bij het versturen: btw per tarief zoals Moneybird rekent (eindtoets).",
    )
    ledger_vat_breakdown = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Per grootboek x btw-tarief, sluit per tarief op vat_breakdown: "
            '[{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]'
        ),
    )

    # --- Accounting sync ---
    accounting_sync_status = models.CharField(
        max_length=20,
        default="pending",
        db_index=True,
        help_text="Sync status: pending/synced/failed/failed_permanent.",
    )
    accounting_synced_at = models.DateTimeField(null=True, blank=True)
    accounting_external_id = models.CharField(max_length=255, blank=True, default="")
    accounting_provider = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Het boekhoudpakket waarin deze boeking staat (gezet bij het boeken).",
    )
    accounting_sync_attempts = models.PositiveIntegerField(default=0)

    # --- Timestamps ---
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        indexes = [
            models.Index(fields=["tenant", "date"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "date", "location"],
                condition=models.Q(is_correction=False),
                name="unique_daily_revenue_per_day_location",
            ),
        ]

    def __str__(self) -> str:
        loc = self.location.name if self.location else "Overig"
        prefix = "Correctie dagomzet" if self.is_correction else "Dagomzet"
        return f"{prefix} {self.date} - {loc}"

    @property
    def effective_booking_date(self) -> dt.date:
        """Boekdatum in de boekhouding: ``booking_date`` of anders de omzetdag."""
        return self.booking_date or self.date

    def mark_synced(
        self,
        external_id: str,
        document_type: str = DailyRevenueDocumentType.JOURNAL,
        provider: str = "",
    ) -> None:
        """Mark daily revenue as successfully synced to accounting system."""
        self.accounting_sync_status = "synced"
        self.accounting_synced_at = timezone.now()
        self.accounting_external_id = external_id
        self.accounting_provider = provider or self.accounting_provider
        self.accounting_document_type = document_type
        if document_type == DailyRevenueDocumentType.EXTERNAL_INVOICE:
            # In dezelfde write: een crash tussen "geboekt" en "betaling open" mag nooit een
            # factuur zonder betalingen achterlaten die niemand meer oppakt (koude blik 3).
            self.accounting_payment_status = "pending"
        self.save(
            update_fields=[
                "accounting_sync_status",
                "accounting_synced_at",
                "accounting_external_id",
                "accounting_provider",
                "accounting_document_type",
                "accounting_payment_status",
                "updated_at",
            ]
        )

    def mark_payment_pending(self) -> None:
        """Betalingen op de externe factuur moeten nog geregistreerd worden."""
        self.accounting_payment_status = "pending"
        self.save(update_fields=["accounting_payment_status", "updated_at"])

    def record_payment_id(self, method: str, payment_id: str) -> None:
        """Bewaar direct na een gelukte betaling het id, zodat een retry hem overslaat."""
        self.accounting_payment_external_ids = {
            **(self.accounting_payment_external_ids or {}),
            method: payment_id,
        }
        self.save(update_fields=["accounting_payment_external_ids", "updated_at"])

    def mark_payment_synced(self) -> None:
        """Alle betalingen staan in de boekhouding."""
        self.accounting_payment_status = "synced"
        self.accounting_payment_synced_at = timezone.now()
        self.save(
            update_fields=[
                "accounting_payment_status",
                "accounting_payment_synced_at",
                "updated_at",
            ]
        )

    def mark_payment_failed(self, *, count: bool = True) -> None:
        """Registratie mislukt, verhoog pogingen (``count``). Na 5: failed_permanent."""
        self.accounting_payment_attempts += int(count)
        self.accounting_payment_status = (
            "failed_permanent" if self.accounting_payment_attempts >= 5 else "failed"
        )
        self.save(
            update_fields=["accounting_payment_status", "accounting_payment_attempts", "updated_at"]
        )

    def mark_sync_failed(self, *, count: bool = True) -> None:
        """Mark sync as failed, increment attempts. After 5: failed_permanent.

        ``count=False``: de koppeling zelf is stuk, dat is geen poging van dit record.
        """
        self.accounting_sync_attempts += int(count)
        if self.accounting_sync_attempts >= 5:
            self.accounting_sync_status = "failed_permanent"
        else:
            self.accounting_sync_status = "failed"
        self.save(
            update_fields=[
                "accounting_sync_status",
                "accounting_sync_attempts",
                "updated_at",
            ]
        )

    def reset_sync(self) -> None:
        """Reset sync status for manual retry. "Zelf boeken" blijft staan (COMMIT_6f)."""
        if self.accounting_sync_status == "self_booked":
            return
        self.accounting_sync_status = "pending"
        self.accounting_sync_attempts = 0
        self.save(
            update_fields=[
                "accounting_sync_status",
                "accounting_sync_attempts",
                "updated_at",
            ]
        )

    def to_export_dict(self) -> dict[str, Any]:
        """Export dagomzet-data als serializable dict voor boekhouding."""
        loc = self.location.name if self.location else "Overig"
        if self.is_correction:
            description = f"Correctie dagomzet MadeFlow {self.date} - {loc}"
        else:
            description = f"Dagomzet MadeFlow {self.date} - {loc} ({self.order_count} bestellingen)"
        return {
            "description": description,
            # Boekdatum: voor een correctie de dag van ontstaan (ADR-0014).
            "date": self.effective_booking_date.isoformat(),
            "is_correction": self.is_correction,
            # pk: geeft een correctie-boeking een unieke referentie (DO...-C<id>) zodat
            # de Moneybird-idempotentie-lookup haar niet met het origineel verwart.
            "id": self.pk,
            "location": loc,
            "order_count": self.order_count,
            "total_excl_vat": str(self.total_excl_vat),
            "total_vat": str(self.total_vat),
            "total_incl_vat": str(self.total_incl_vat),
            "category_breakdown": self.category_breakdown,
            "vat_breakdown": self.vat_breakdown,
            "payment_breakdown": self.payment_breakdown,
            "ledger_vat_breakdown": self.ledger_vat_breakdown,
            "currency": "EUR",
        }
