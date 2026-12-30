"""Invoice, InvoiceCounter, and InvoiceCreditCounter models."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import models
from django.utils import timezone

from core.language_policy import SUPPORTED_LANGUAGES
from core.managers import TenantQuerySet
from core.storage import tenant_upload_path_yearly
from orders.services.invoice_pay_token import make_pay_token

if TYPE_CHECKING:
    from core.models import Tenant


# Een sync die "gefaald" is omvat zowel een herstelbare poging (`failed`) als een
# definitief opgegeven poging (`failed_permanent`, na 5 keer). Beide tellen overal
# mee als "niet gesynct": het belletje, de instellingen-teller en de doorklik-filter
# gebruiken deze ene definitie zodat de getallen niet uiteenlopen.
FAILED_SYNC_STATUSES = ("failed", "failed_permanent")


class Invoice(models.Model):
    """
    Factuur gekoppeld aan een of meerdere orders.

    Relatie: Order.invoice FK -> Invoice (many-to-one).
    Nu: 1 order = 1 factuur.
    Later (B2B): meerdere orders = 1 verzamelfactuur.

    JURIDISCH DOCUMENT: alle inhoudelijke data wordt gesnapshot bij aanmaken.
    Totalen, regeldetails, BTW-uitsplitsing en klantgegevens zijn bevroren.
    Wijzigingen alleen via creditfactuur (buiten scope).
    """

    objects = TenantQuerySet.as_manager()

    # --- Identificatie ---
    invoice_number = models.CharField(
        max_length=30,
        db_index=True,
        help_text="Uniek factuurnummer, bijv. MF-2026-0001",
    )
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.PROTECT,
        related_name="invoices",
        help_text="Tenant die deze factuur heeft uitgegeven. Expliciete FK, niet afgeleid.",
    )

    # Betaald vóór of bij levering: de verkoop staat al in de dagomzet en deze factuur is
    # alleen het document voor de klant (kopiebon op naam). Gaat niet naar het pakket.
    via_dagomzet = models.BooleanField(
        default=False,
        help_text="Kopiebon: de verkoop is betaald en staat in de dagomzet, niet in het pakket.",
    )
    # Creditdocument op een kopiebon: de min-regel in de dagomzet die het boekt (één keer).
    min_omzet = models.OneToOneField(
        "orders.DailyRevenue",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="kopiebon_credit",
        help_text="Min-regel in de dagomzet voor dit creditdocument op een kopiebon.",
    )

    # --- Credit note velden ---
    is_credit_note = models.BooleanField(
        default=False,
        help_text="Is dit een creditfactuur?",
    )
    credit_for = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="credit_notes",
        help_text="Originele factuur waarvoor deze creditnota is aangemaakt.",
    )
    # --- Aanvullende factuur (bijbestelling na de factuur) ---
    aanvulling_op = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="aanvullingen",
        help_text=(
            "Originele factuur waarop deze factuur een aanvulling is: wat de klant na "
            "de factuur bij de bestelling bestelde (docs/features/aanvullende-factuur.md)."
        ),
    )
    # Creditfactuur die MadeFlow zelf maakte omdat de klant de bestelling verlaagde: telt
    # mee bij wat gefactureerd is (een credit van de bakker niet; die gaat over levering).
    bij_klantverlaging = models.BooleanField(
        default=False,
        help_text="Automatische creditfactuur: de klant verlaagde de gefactureerde bestelling.",
    )
    correction_reason = models.TextField(
        blank=True,
        default="",
        help_text="Reden voor de creditfactuur.",
    )

    # --- Datums ---
    invoice_date = models.DateField(
        help_text="Factuurdatum. Gezet door systeem (date.today), niet door bakker.",
    )
    due_date = models.DateField(
        help_text="Vervaldatum (snapshot van invoice_date + payment_terms_days bij aanmaken).",
    )

    # --- Snapshot totalen (bevroren bij aanmaken) ---
    total_excl_vat = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Totaal excl. BTW op moment van factureren. Onveranderlijk.",
    )
    total_vat = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Totaal BTW op moment van factureren. Onveranderlijk.",
    )
    total_incl_vat = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Totaal incl. BTW op moment van factureren. Onveranderlijk.",
    )

    # --- Snapshot regeldetails (bevroren bij aanmaken) ---
    line_items = models.JSONField(
        default=list,
        help_text=(
            "Snapshot orderregels bij aanmaken. Onveranderlijk. "
            "Bedragen als string (Decimal-veilig)."
        ),
    )
    vat_breakdown = models.JSONField(
        default=list,
        help_text=(
            "Snapshot BTW-uitsplitsing bij aanmaken. Onveranderlijk. "
            "Bedragen als string (Decimal-veilig)."
        ),
    )

    # --- Snapshot klantgegevens (bevroren bij aanmaken) ---
    recipient_snapshot = models.JSONField(
        default=dict,
        help_text="Snapshot klantgegevens bij aanmaken. Onveranderlijk.",
    )
    # Documenttaal, bevroren bij aanmaken (COMMIT_62). Oude documenten blijven NL.
    language = models.CharField(
        max_length=2,
        choices=[(code, code) for code in SUPPORTED_LANGUAGES],
        default="nl",
        help_text="Taal van het document: nl, en, de of fr. Onveranderlijk na aanmaken.",
    )

    # --- Betaalstatus (mag muteren - betaling kan later binnenkomen) ---
    is_paid = models.BooleanField(
        default=False,
        help_text="Is deze factuur betaald?",
    )
    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Datum/tijd van betaling.",
    )
    refunded_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Creditfactuur: moment waarop het bedrag terug is bij de klant.",
    )
    payment_link_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Mollie Payment Link URL voor directe betaling.",
    )

    mollie_payment_link_id = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        help_text="Mollie Payment Link ID voor webhook-matching.",
    )

    pay_token = models.CharField(
        max_length=32,
        unique=True,
        default=make_pay_token,
        help_text=(
            "Onraadbaar 32-hex token voor de publieke betaalpagina van deze factuur. "
            "Wordt bij aanmaken gezet en nooit handmatig ingevuld."
        ),
    )

    # --- Herinneringen ---
    reminder_count = models.PositiveIntegerField(
        default=0,
        help_text="Aantal verstuurde betalingsherinneringen.",
    )
    last_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de laatste herinnering verstuurd is.",
    )

    # --- Aanmaning (eigen spoor, geen derde herinneringstrede) ---
    dunning_ready_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer de aanmaning is klaargezet door de herinneringsautomaat. "
            "Klaarzetten is geen versturen: de eigenaar controleert en verstuurt zelf."
        ),
    )
    dunning_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de eigenaar de aanmaning daadwerkelijk verstuurd heeft.",
    )

    # --- Externe koppelingen ---
    external_reference = models.CharField(
        max_length=100,
        blank=True,
        default="",
        db_index=True,
        help_text="Referentie in extern boekhoudsysteem (bijv. Moneybird factuur-ID).",
    )

    # --- PDF ---
    pdf_file = models.FileField(
        upload_to=tenant_upload_path_yearly("invoices/pdf/"),
        blank=True,
        null=True,
        help_text="Opgeslagen factuur-PDF. Eenmaal gegenereerd, nooit overschreven.",
    )
    pdf_generated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de PDF succesvol gegenereerd is. None = nog geen PDF.",
    )

    # --- Verzendstatus ---
    sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de factuur verstuurd is (email) of gedownload (bakker).",
    )

    # --- Accounting sync ---
    accounting_sync_status = models.CharField(
        max_length=20,
        default="skipped",
        db_index=True,
        help_text="Sync status: skipped/pending/synced/failed/failed_permanent.",
    )
    accounting_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de factuur voor het laatst gesyncet is naar boekhoudpakket.",
    )
    accounting_external_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="ID van deze factuur in het externe boekhoudpakket.",
    )
    accounting_provider = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Het boekhoudpakket waarin deze factuur staat (gezet bij het boeken).",
    )
    accounting_sync_attempts = models.PositiveIntegerField(
        default=0,
        help_text="Aantal sync-pogingen. Na 5 wordt status failed_permanent.",
    )

    accounting_sent_vat = models.JSONField(
        default=dict,
        blank=True,
        help_text="Momentopname bij het versturen: btw per tarief zoals Moneybird rekent (eindtoets).",
    )

    # --- Accounting payment registratie (los spoor van de factuur-sync hierboven) ---
    accounting_payment_status = models.CharField(
        max_length=20,
        default="skipped",
        db_index=True,
        help_text="Betaling-registratie status: skipped/pending/synced/failed/failed_permanent.",
    )
    accounting_payment_synced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de betaling voor het laatst naar het boekhoudpakket geregistreerd is.",
    )
    accounting_payment_external_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="ID van de geregistreerde betaling in het externe boekhoudpakket.",
    )
    accounting_payment_attempts = models.PositiveIntegerField(
        default=0,
        help_text="Aantal registratie-pogingen. Na 5 wordt status failed_permanent.",
    )

    # --- Timestamps ---
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-invoice_date", "-created_at"]
        indexes = [
            models.Index(fields=["invoice_date"]),
            models.Index(fields=["sent_at"]),
            models.Index(fields=["tenant", "is_paid"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "invoice_number"],
                name="unique_invoice_number_per_tenant",
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=SUPPORTED_LANGUAGES),
                name="invoice_language_supported",
            ),
        ]

    def __str__(self) -> str:
        return self.invoice_number

    def save(self, *args: Any, **kwargs: Any) -> None:
        """De documenttaal wordt bij aanmaken bevroren en verandert daarna nooit (COMMIT_62)."""
        update_fields = kwargs.get("update_fields")
        if self.pk and (update_fields is None or "language" in update_fields):
            oud = type(self).objects.filter(pk=self.pk).values_list("language", flat=True).first()
            if oud is not None and oud != self.language:
                raise ValueError("De taal van een factuur verandert nooit na aanmaken.")
        super().save(*args, **kwargs)

    @property
    def is_aanvulling(self) -> bool:
        """Is dit een aanvullende factuur op een eerdere factuur?"""
        return self.aanvulling_op_id is not None

    @property
    def is_overdue(self) -> bool:
        """Is de factuur over de vervaldatum heen?"""
        if self.is_credit_note:
            # Een creditfactuur is geld van de bakker naar de klant: nooit te laat.
            return False
        return not self.is_paid and self.due_date < date.today()

    @property
    def reminder_stage(self) -> int:
        """Welke herinneringstrede is bereikt: 0 = geen, 1 = 1e, 2 = 2e.

        Afgeleid uit ``reminder_count`` zodat handmatige en automatische
        herinneringen dezelfde ladder gebruiken. Geplafonneerd op 2: de
        aanmaning is een eigen spoor (``dunning_ready_at``), geen derde trede,
        dus een teller die door historisch handwerk hoger staat schuift niet
        stilletjes door naar een niet-bestaande trede.
        """
        return min(self.reminder_count, 2)

    @property
    def is_dunning_ready(self) -> bool:
        """Staat de aanmaning klaar om door de eigenaar verstuurd te worden?"""
        return (
            self.dunning_ready_at is not None and self.dunning_sent_at is None and not self.is_paid
        )

    @property
    def has_pdf(self) -> bool:
        """Is er een PDF gegenereerd?"""
        return self.pdf_generated_at is not None and bool(self.pdf_file)

    @property
    def credit_refund_status(self) -> str:
        """Terugbetaal-status van een creditfactuur.

        ``refunded`` als het geld terug is (``refunded_at`` of een geslaagde
        Mollie-refund), anders volgt de status uit de laatste gekoppelde refund:
        geen refund = ``refund_open`` (de bakker maakt zelf over), lopend of
        wachtend = ``refund_running``, mislukt of geannuleerd = ``refund_failed``.
        Leest ``credit_refunds.all()`` zodat een ``prefetch_related`` op de lijst
        geen query per rij kost.
        """
        from payments.models import Refund

        if self.refunded_at is not None:
            return "refunded"
        refunds = list(self.credit_refunds.all())
        if not refunds:
            return "refund_open"
        latest = max(refunds, key=lambda refund: (refund.created_at, refund.pk))
        if latest.status == Refund.STATUS_REFUNDED:
            return "refunded"
        if latest.status in (Refund.STATUS_FAILED, Refund.STATUS_CANCELED):
            return "refund_failed"
        return "refund_running"

    @property
    def status(self) -> str:
        """Afgeleide status op basis van losse velden.

        Creditfacturen hebben een eigen statusreeks: ze betekenen geld terug
        naar de klant, dus nooit open, te laat of concept. Zie
        ``credit_refund_status`` en ``docs/features/creditfactuur-terugstorten.md``.

        ``overdue`` vereist een verzenddatum: een factuur die de klant nooit
        gekregen heeft kan niet te laat betaald zijn. Zonder die eis stond een
        oud concept als "Te laat" in de lijst, alsof de klant in gebreke was
        terwijl de bakker hem simpelweg nooit verstuurd had.
        """
        if self.is_credit_note:
            return self.credit_refund_status
        if self.is_paid:
            return "paid"
        if self.is_overdue and self.sent_at:
            return "overdue"
        if self.sent_at:
            return "sent"
        if self.has_pdf:
            return "final"
        return "draft"

    def mark_synced(self, external_id: str, provider: str = "") -> None:
        """Mark invoice as successfully synced to accounting system."""
        self.accounting_sync_status = "synced"
        self.accounting_synced_at = timezone.now()
        self.accounting_external_id = external_id
        self.accounting_provider = provider or self.accounting_provider
        self.save(
            update_fields=[
                "accounting_sync_status",
                "accounting_synced_at",
                "accounting_external_id",
                "accounting_provider",
                "updated_at",
            ]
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

    def mark_payment_pending(self) -> None:
        """Markeer dat de betaling-registratie naar de boekhouding nog moet gebeuren."""
        self.accounting_payment_status = "pending"
        self.save(update_fields=["accounting_payment_status", "updated_at"])

    def mark_payment_synced(self, external_id: str) -> None:
        """Markeer de betaling als succesvol geregistreerd in de boekhouding."""
        self.accounting_payment_status = "synced"
        self.accounting_payment_synced_at = timezone.now()
        self.accounting_payment_external_id = external_id
        self.save(
            update_fields=[
                "accounting_payment_status",
                "accounting_payment_synced_at",
                "accounting_payment_external_id",
                "updated_at",
            ]
        )

    def mark_payment_failed(self, *, count: bool = True) -> None:
        """Markeer registratie als mislukt, verhoog pogingen (``count``). Na 5: failed_permanent."""
        self.accounting_payment_attempts += int(count)
        if self.accounting_payment_attempts >= 5:
            self.accounting_payment_status = "failed_permanent"
        else:
            self.accounting_payment_status = "failed"
        self.save(
            update_fields=[
                "accounting_payment_status",
                "accounting_payment_attempts",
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
        """Export factuurdata als serializable dict voor boekhouding."""
        return {
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date.isoformat(),
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "is_credit_note": self.is_credit_note,
            "credit_for_number": self.credit_for.invoice_number if self.credit_for else None,
            "recipient": self.recipient_snapshot,
            "line_items": self.line_items,
            "vat_breakdown": self.vat_breakdown,
            "total_excl_vat": str(self.total_excl_vat),
            "total_vat": str(self.total_vat),
            "total_incl_vat": str(self.total_incl_vat),
            "status": self.status,
            "is_paid": self.is_paid,
            "paid_at": self.paid_at.isoformat() if self.paid_at else None,
            "tenant_name": self.tenant.name,
            "currency": "EUR",
            "payment_term_days": getattr(
                getattr(self.tenant, "brandkit", None),
                "invoice_payment_terms_days",
                14,
            ),
            "order_numbers": [o.order_number for o in self.orders.all() if o.order_number],
        }


class InvoiceCounter(models.Model):
    """
    Atomaire teller voor factuurnummers per tenant per jaar.

    Gebruik altijd via InvoiceCounter.next_number() binnen transaction.atomic().

    LET OP bij race condition op create-path: get_or_create is niet atomic.
    Bij gelijktijdige eerste factuur van een nieuw jaar kan IntegrityError optreden
    op unique_together. De aanroepende code vangt dit op met retry (max 3x).
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="invoice_counters",
    )
    year = models.PositiveIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("tenant", "year")]

    def __str__(self) -> str:
        return f"{self.tenant.slug}-{self.year}: {self.last_number}"

    @classmethod
    def next_number(cls, tenant: Tenant, year: int) -> int:
        """
        Atomair ophogen en teruggeven van volgend nummer.

        MOET aangeroepen worden binnen transaction.atomic().
        Bij IntegrityError op create-path: retry (aanroepende code).
        """
        counter, _created = cls.objects.select_for_update().get_or_create(
            tenant=tenant,
            year=year,
            defaults={"last_number": 0},
        )
        counter.last_number = models.F("last_number") + 1
        counter.save(update_fields=["last_number"])
        counter.refresh_from_db()
        return int(counter.last_number)


class InvoiceCreditCounter(models.Model):
    """
    Atomaire teller voor creditfactuurnummers per tenant per jaar.

    Zelfde patroon als InvoiceCounter, maar aparte nummering.
    Gebruik altijd via InvoiceCreditCounter.next_number() binnen transaction.atomic().
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="invoice_credit_counters",
    )
    year = models.PositiveIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("tenant", "year")]

    def __str__(self) -> str:
        return f"{self.tenant.slug}-CN-{self.year}: {self.last_number}"

    @classmethod
    def next_number(cls, tenant: Tenant, year: int) -> int:
        """
        Atomair ophogen en teruggeven van volgend nummer.

        MOET aangeroepen worden binnen transaction.atomic().
        Bij IntegrityError op create-path: retry (aanroepende code).
        """
        counter, _created = cls.objects.select_for_update().get_or_create(
            tenant=tenant,
            year=year,
            defaults={"last_number": 0},
        )
        counter.last_number = models.F("last_number") + 1
        counter.save(update_fields=["last_number"])
        counter.refresh_from_db()
        return int(counter.last_number)
