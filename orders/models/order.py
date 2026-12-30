"""Order-model: hoofdentiteit voor een bestelling.

Bewust >400 regels: god-class waarvan body-split een aparte refactor-klasse
is (zie PLAN_GODFILES_OPRUIMEN Buiten scope). Andere klassen die voorheen
in dit bestand stonden zijn opgesplitst naar peer-files in dezelfde
package: order_line.py, order_counter.py, order_status_log.py,
split_operation_log.py.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy, pgettext_lazy

from core.language_policy import SUPPORTED_LANGUAGES

from .order_counter import OrderCounter
from .order_payment_properties import OrderPaymentPropertiesMixin
from .order_queryset import OrderQuerySet

if TYPE_CHECKING:
    from core.models import Tenant


class OrderCreatedVia(models.TextChoices):
    """Bron van een order. Intern veld, niet in API of UI exposen."""

    WEBSHOP = "webshop", "Webshop"
    STAFF_BACKOFFICE = "staff_backoffice", "Backoffice (medewerker)"
    RECURRING_CRON = "recurring_cron", "Abonnement (cron)"
    KASSA = "kassa", "Kassa"
    VANDAAG_RESERVERING = "vandaag_reservering", "Reserveer direct (vandaag nog te koop)"
    # Interne bestelling voor een eigen verkooppunt: prijs 0, geen omzet.
    INTERN = "intern", "Eigen verkooppunt (intern)"


class Order(OrderPaymentPropertiesMixin, models.Model):
    """
    Represents an order in the bakery domain.

    Orders can originate from the webshop (guest checkout), the kassa
    (counter sale), or the B2B portal. The pickup_date is the PRIMARY
    date for planning afhaalorders. Bezorgorders gebruiken production_date.
    """

    objects = OrderQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="orders",
    )

    FULFILMENT_CHOICES = [
        ("pickup", pgettext_lazy("ordertype", "Pickup")),
        ("delivery", pgettext_lazy("ordertype", "Delivery")),
        ("counter", pgettext_lazy("ordertype", "Counter")),
        ("digital", pgettext_lazy("ordertype", "Digital")),
    ]

    INVOICE_STATUS_CHOICES = [
        ("", "N.v.t."),
        ("open", "Open"),
        ("paid", "Betaald"),
        ("overdue", "Te laat"),
    ]

    STATUS_CHOICES = [
        ("pending", gettext_lazy("Wacht op betaling")),
        ("processing", gettext_lazy("In behandeling")),
        ("ready_pickup", gettext_lazy("Klaar voor afhaal")),
        ("ready_shipping", gettext_lazy("Klaar voor verzending")),
        ("completed", gettext_lazy("Afgerond")),
        ("cancelled", gettext_lazy("Geannuleerd")),
        ("refunded", gettext_lazy("Terugbetaald")),
        ("failed", gettext_lazy("Betaling mislukt")),
    ]

    PAYMENT_METHOD_CHOICES = [
        ("mollie", gettext_lazy("Online betaling")),
        ("cod", gettext_lazy("Contant / pin")),
        # Kassa-instrumenten (additief, COMMIT_3). "cod" blijft bestaan met de
        # betekenis "betaalt bij afhalen, instrument nog onbekend".
        ("contant", gettext_lazy("Contant")),
        ("pin", pgettext_lazy("betaalknop", "Pin")),
        ("on_account", gettext_lazy("Op rekening")),
        ("not_paid", gettext_lazy("Nog niet betaald")),
        # Webshop-checkout via eigen BTCPay-store (PLAN_BITCOIN_BETAALMETHODE).
        ("bitcoin", gettext_lazy("Bitcoin")),
        # Pin op een terminal buiten Mollie om via de kassa (CCV of Pin Vandaag). Een eigen
        # waarde en niet "mollie": dit geld komt niet via de Mollie-uitbetaling binnen. De
        # waarde blijft "ccv" (boekhoudrol, Exact, SnelStart); alleen het label is neutraal
        # (docs/features/ccv-pinterminal.md, docs/features/pinvandaag-pinterminal.md).
        ("ccv", gettext_lazy("Pin (extern)")),
        # Betaald met een cadeaubon met saldo (docs/features/kassa-cadeaubon.md). Alleen gezet
        # door vouchers/services/redemption.py als de bon het laatste openstaande deel dekt.
        ("cadeaubon", gettext_lazy("Cadeaubon")),
    ]

    order_number = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        db_index=True,
        help_text="Auto-generated order number (format: BLU-2026-0042)",
    )
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="orders"
    )
    pickup_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Date when order should be picked up. Null for delivery orders.",
    )
    pickup_time_start = models.TimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text=(
            "Starttijd van het gekozen afhaal-tijdsblok. Null voor delivery, 'geen "
            "voorkeur', of tenants zonder tijdsblokken. Geen FK naar PickupSlot: Order is "
            "een historisch record."
        ),
    )
    delivery_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Date when order should be delivered. Null for pickup orders.",
    )
    pickup_location = models.ForeignKey(
        "PickupLocation",
        on_delete=models.PROTECT,
        related_name="orders",
        null=True,
        blank=True,
        help_text="Location where order will be picked up",
    )
    status = models.CharField(
        max_length=50,
        choices=STATUS_CHOICES,
        db_index=True,
        help_text="Order status",
    )
    payment_method = models.CharField(
        max_length=64,
        choices=PAYMENT_METHOD_CHOICES,
        blank=True,
        help_text="Payment method: mollie, cod, on_account, not_paid",
    )
    receipt_email = models.EmailField(
        blank=True,
        help_text=(
            "Optioneel e-mailadres voor de kassa-bon. Bewaard op de order zodat "
            "een asynchrone betaling (QR/Mollie-webhook) de bon later kan sturen."
        ),
    )
    kassa_settle_on_payment = models.BooleanField(
        default=False,
        help_text=(
            "Marker: deze afhaal-order wordt aan de kassa via QR betaald en moet "
            "door de Mollie-webhook direct op 'afgehaald' (completed) gezet worden. "
            "Analoog aan fulfilment_type='counter' voor toonbankverkoop."
        ),
    )
    order_date = models.DateTimeField(help_text="When order was created")
    total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text="Ordertotaal inclusief BTW",
    )
    total_tax = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        help_text="Totaal BTW-bedrag voor deze order",
    )
    notes = models.TextField(blank=True, db_index=True, help_text="Optional order notes")
    # --- Platform fields ---
    fulfilment_type = models.CharField(
        max_length=10,
        choices=FULFILMENT_CHOICES,
        default="pickup",
        db_index=True,
        help_text=(
            "Fulfilment type: pickup (afhalen), delivery (bezorgen), counter (winkelverkoop), "
            "digital (alleen digitale producten, per mail)"
        ),
    )
    production_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Date when order should be produced. Auto-set for pickup/counter, manual for delivery.",
    )
    track_trace_code = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Track & trace code voor bezorgorders.",
    )
    track_trace_url = models.URLField(
        blank=True,
        null=True,
        help_text="Track & trace URL voor bezorgorders.",
    )
    SHIPPING_METHOD_CHOICES = [
        ("", "Geen"),
        ("pakket", "Pakket"),
        ("brievenbuspakje", "Brievenbuspakje"),
    ]
    shipping_method = models.CharField(
        max_length=20,
        blank=True,
        default="",
        choices=SHIPPING_METHOD_CHOICES,
        help_text="Verzonden per post als pakket of brievenbuspakje. Leeg = geen post.",
    )
    ingepakt_op = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Moment waarop de bakker een post-bestelling als ingepakt meldde.",
    )
    is_seen = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Whether bakery has seen this order in the inbox. Auto-set to True when opened.",
    )
    wants_invoice = models.BooleanField(
        default=False,
        help_text="Klant wil een factuur ontvangen bij deze bestelling.",
    )
    accountkorting_bij_plaatsen = models.BooleanField(
        null=True,
        blank=True,
        help_text=(
            "Gold de persoonlijke accountkorting bij plaatsen? Leeg = onbekend "
            "(bestelling van vóór 26 nov 2026); een klantwijziging leidt het dan af "
            "uit de regels. Zie docs/features/order-wijziging.md."
        ),
    )
    invoice_status = models.CharField(
        max_length=10,
        choices=INVOICE_STATUS_CHOICES,
        blank=True,
        default="",
        db_index=True,
        help_text="Invoice status for B2B/on-account orders. Empty for regular orders.",
    )
    invoice = models.ForeignKey(
        "orders.Invoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
        help_text="Gekoppelde factuur. PROTECT: factuur mag niet verwijderd worden zolang orders gekoppeld zijn.",
    )
    # Taal van de schermen waarin de klant bestelde (COMMIT_47); oude orders zijn NL.
    language = models.CharField(
        max_length=2,
        choices=[(code, code) for code in SUPPORTED_LANGUAGES],
        default="nl",
        help_text="Ordertaal: nl, en, de of fr. Bepaalt latere mails en documenten.",
    )
    # --- Order-betaallink (betaalverzoek) ---
    payment_link_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Mollie Payment Link URL voor het betaalverzoek op deze order.",
    )
    mollie_payment_link_id = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        db_index=True,
        help_text="Mollie Payment Link ID voor webhook-matching van de order-betaallink.",
    )
    daily_revenue = models.ForeignKey(
        "orders.DailyRevenue",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
        help_text="Dagomzet-boeking waar deze order in zit.",
    )
    # Wie en welk toestel een kassaverkoop deed, voor het dagrapport (PLAN_KASSA_RECHTEN_EN_
    # DAGRAPPORT). Alleen nieuwe verkopen; leeg = onbekend of geen kassa. De toestelnaam als
    # tekst: zo blijft hij staan als het toestel later wordt ingetrokken of hernoemd.
    kassa_medewerker = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Kassa: de medewerker die afrekende.",
    )
    kassa_toestel_naam = models.CharField(
        max_length=60, blank=True, default="", help_text="Kassa: het toestel van de verkoop."
    )
    tracking_token = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        help_text="Plaintext tracking token (UUID4). Used in all customer-facing URLs.",
    )
    tracking_token_hash = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        db_index=True,
        help_text="SHA256 hash of tracking token. Plaintext token is never stored.",
    )
    import_reference = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        db_index=True,
        help_text="Herkomst-referentie voor geimporteerde orders, bijv. woo:12345",
    )
    # --- Pending modification (COMMIT_13): bijbetaal-flow via Mollie ---
    pending_modification_data = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Pending wijziging die wacht op Mollie-bijbetaling. JSON-blob met "
            "gewenste eindstaat (bv. nieuwe lines). Wordt naar werkelijke "
            "regels gepromoveerd na succesvolle webhook, of weggegooid bij "
            "failure/expiry."
        ),
    )
    pending_payment_id = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        db_index=True,
        help_text="Mollie payment-ID voor de pending bijbetaling. Wis na promote/rollback.",
    )
    pending_modification_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Hard timeout (default now+30min). Cleanup-command "
            "`cleanup_expired_pending_modifications` rolt expired pending terug."
        ),
    )
    # --- Denormalized billing/shipping contact + address info ---
    billing_company = models.CharField(
        max_length=255,
        blank=True,
        help_text="Bedrijfsnaam facturatie",
    )
    billing_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Volledige naam facturatiecontact",
    )
    billing_email = models.EmailField(
        blank=True,
        help_text="E-mailadres facturatie",
    )
    billing_phone = models.CharField(
        max_length=64,
        blank=True,
        help_text="Telefoonnummer facturatie",
    )
    billing_address_1 = models.CharField(
        max_length=255,
        blank=True,
        help_text="Factuuradres regel 1",
    )
    billing_address_2 = models.CharField(
        max_length=255,
        blank=True,
        help_text="Factuuradres regel 2",
    )
    billing_postcode = models.CharField(
        max_length=32,
        blank=True,
        help_text="Postcode facturatie",
    )
    billing_city = models.CharField(
        max_length=255,
        blank=True,
        help_text="Plaats facturatie",
    )
    billing_country = models.CharField(
        max_length=2,
        blank=True,
        help_text="Landcode facturatie (ISO 3166-1 alpha-2)",
    )
    billing_vat_id = models.CharField(
        max_length=50,
        blank=True,
        help_text="VAT identification number on invoice (optional)",
    )
    billing_kvk_number = models.CharField(
        max_length=20,
        blank=True,
        help_text="KvK (Chamber of Commerce) number on invoice (optional)",
    )
    shipping_company = models.CharField(
        max_length=255,
        blank=True,
        help_text="Bedrijfsnaam verzending",
    )
    shipping_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Volledige naam verzendcontact",
    )
    shipping_address_1 = models.CharField(
        max_length=255,
        blank=True,
        help_text="Verzendadres regel 1",
    )
    shipping_address_2 = models.CharField(
        max_length=255,
        blank=True,
        help_text="Verzendadres regel 2",
    )
    shipping_street = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Straat, afgeleid uit verzendadres regel 1 (voor de vervoerder).",
    )
    shipping_house_number = models.CharField(
        max_length=16,
        blank=True,
        null=True,
        help_text="Huisnummer, afgeleid uit verzendadres regel 1.",
    )
    shipping_house_number_suffix = models.CharField(
        max_length=16,
        blank=True,
        null=True,
        help_text="Huisnummertoevoeging, afgeleid uit verzendadres regel 1.",
    )
    shipping_postcode = models.CharField(
        max_length=32,
        blank=True,
        help_text="Postcode verzending",
    )
    shipping_city = models.CharField(
        max_length=255,
        blank=True,
        help_text="Plaats verzending",
    )
    shipping_country = models.CharField(
        max_length=2,
        blank=True,
        help_text="Landcode verzending (ISO 3166-1 alpha-2)",
    )
    # --- Email tracking / deduplicatie ---
    cancellation_reason = models.TextField(
        blank=True,
        default="",
        help_text="Reden voor annulering (optioneel).",
    )
    payment_failed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop betaling mislukte. Start 24u reminder timer.",
    )
    refunded_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop Mollie refund succesvol is uitgevoerd.",
    )
    checkout_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop checkout herinnering (1u) verstuurd is.",
    )
    payment_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop betaalherinnering (24u) verstuurd is.",
    )
    baking_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop bakdag herinnering verstuurd is.",
    )
    review_request_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop review uitnodiging verstuurd is.",
    )
    confirmation_email_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop bevestigingsmail verstuurd is. Idempotency guard.",
    )
    bakery_notification_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip waarop bakker-notificatie verstuurd is. Idempotency guard.",
    )
    pickup_date_changed_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Voorkomt dubbele datum-gewijzigd email.",
    )
    # --- Order splitting fields ---
    split_parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="split_children",
        db_index=True,
        help_text="Parent order if this order was created by splitting another order",
    )
    at_open_table = models.BooleanField(
        default=False,
        help_text=(
            "Loopt nog aan een tafel in de kassa. Zulke bestellingen horen niet "
            "in de bakkerslijst of het productie-overzicht: ze zijn nog niet af "
            "en worden pas bij het afrekenen echte omzet."
        ),
    )
    is_split_parent = models.BooleanField(
        default=False,
        db_index=True,
        help_text="True if this order has been split into child orders. Parent retains its real status.",
    )
    paid_via_split_parent = models.BooleanField(
        default=False,
        help_text="Kind van een betaalde split: voldaan via de moeder-order, geen eigen Payment-record.",
    )
    split_covered_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Bedrag dat de moeder-order dekte op het moment van splitsen (= kind-totaal toen). "
            "Stuurt het openstaand saldo van een paid_via_split_parent-kind: een latere ophoging "
            "boven dit bedrag is een restbedrag dat aan de balie geïnd mag worden."
        ),
    )
    payment_term_days = models.PositiveIntegerField(null=True, blank=True)
    idempotency_key = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Client-generated UUID to prevent duplicate order creation.",
    )
    created_via = models.CharField(
        max_length=20,
        choices=OrderCreatedVia.choices,
        default="",
        blank=True,
        help_text=(
            "Bron van order-creatie (webshop/staff_backoffice/recurring_cron). "
            "Leeg = pre-fix (vóór mei 2026). Intern veld, niet in API of UI."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text=(
            "Tijdstip van de overgang naar 'voltooid' (het geld-binnen-moment voor "
            "balie-betalingen). Gezet door OrderStatusService.transition; gelezen door "
            "de dagomzet-generator (geld-binnen-dag). NULL voor geparkeerde historie."
        ),
    )

    class Meta:
        app_label = "orders"
        ordering = ["-pickup_date", "-order_date"]
        indexes = [
            models.Index(fields=["pickup_date"]),
            models.Index(fields=["pickup_location"]),
            models.Index(fields=["status"]),
            models.Index(fields=["customer"]),
            models.Index(fields=["pickup_date", "pickup_location"]),
            models.Index(fields=["split_parent"]),
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["tenant", "pickup_date"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "idempotency_key"],
                name="unique_idempotency_key_per_tenant",
                condition=models.Q(idempotency_key__isnull=False),
            ),
            models.UniqueConstraint(
                fields=["tenant", "order_number"],
                name="unique_order_number_per_tenant",
                condition=models.Q(order_number__isnull=False),
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=SUPPORTED_LANGUAGES),
                name="order_language_supported",
            ),
        ]

    def _generate_order_number(self) -> str:
        """Generate a unique order number in format {prefix}-{year}-{sequence:04d}.

        Uses OrderCounter for atomic, race-safe number generation.
        MUST be called within transaction.atomic().
        """
        tenant = self.tenant
        prefix = tenant.order_prefix or "ORD"
        year = timezone.now().year
        seq = OrderCounter.next_number(prefix, year)
        return f"{prefix}-{year}-{seq:04d}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save the order, generating order_number and tracking token for new orders."""
        if not self.order_number and self._state.adding:
            self.order_number = self._generate_order_number()
        if not self.tracking_token:
            self.set_tracking_token()
        super().save(*args, **kwargs)

    @staticmethod
    def _hash_token(plain_token: str) -> str:
        """Hash a plaintext tracking token with SHA256."""
        import hashlib

        return hashlib.sha256(plain_token.encode()).hexdigest()

    def set_tracking_token(self) -> str:
        """
        Generate a new tracking token, store both plaintext UUID and hash,
        return the plaintext.
        """
        plain_token = str(uuid.uuid4())
        self.tracking_token = uuid.UUID(plain_token)
        self.tracking_token_hash = self._hash_token(plain_token)
        return plain_token

    @classmethod
    def get_by_tracking_token(cls, plain_token: str, tenant: Tenant) -> Order | None:
        """Look up an order by plaintext tracking token (UUID index lookup).

        The lookup is always scoped to *tenant* to prevent cross-tenant
        data leakage via guessed/leaked tokens.
        """
        try:
            token_uuid = uuid.UUID(plain_token)
        except (ValueError, AttributeError, TypeError):
            return None
        try:
            return cls.objects.filter(tenant=tenant).get(tracking_token=token_uuid)
        except cls.DoesNotExist:
            return None

    def __str__(self) -> str:
        order_id = self.order_number or "?"
        date_str = self.pickup_date or "no pickup date"
        return f"Order #{order_id} - {self.customer.name} ({date_str})"

    @property
    def fulfilment_date(self) -> date | None:
        """De relevante datum voor deze order: bezorgdatum of afhaaldatum.

        Voor delivery-orders: delivery_date. Voor pickup-orders: pickup_date.
        Voor counter-orders: None (toonbankverkoop heeft geen fulfilment-datum).
        Templates en serializers kunnen dit gebruiken om de juiste datum te
        tonen zonder per locatie te checken op fulfilment_type.
        Voor digital-orders (alleen recepten per mail): de besteldag, zodat ze
        niet als "nog inplannen" of zonder datum in lijsten belanden.
        """
        if self.fulfilment_type == "delivery":
            return self.delivery_date
        if self.is_digital:
            return timezone.localdate(self.order_date) if self.order_date else None
        return self.pickup_date

    @property
    def is_digital(self) -> bool:
        """True voor een order met alleen digitale producten (recepten per mail)."""
        return self.fulfilment_type == "digital"

    @property
    def location_display(self) -> str:
        """Leesbare locatie voor read-sides (lijst-API en QuickView delen dit).

        Voor delivery-orders: de verzendstad, of "Bezorging" als die leeg is.
        Voor pickup/counter-orders: de naam van de afhaallocatie, of "" als er
        geen locatie is. Eén bron zodat de lijst-API en QuickView niet uiteenlopen.
        """
        fulfilment = self.fulfilment_type or "pickup"
        if fulfilment == "digital":
            return "Download"
        if fulfilment == "delivery":
            return (self.shipping_city or "").strip() or "Bezorging"
        return self.pickup_location.name if self.pickup_location else ""

    @property
    def is_intern(self) -> bool:
        """Interne bestelling voor een eigen verkooppunt (geen omzet)."""
        return self.created_via == OrderCreatedVia.INTERN

    @property
    def is_retail(self) -> bool:
        """
        Check if this order is a retail order (no company name).

        An order is retail if billing_company is empty, None, or whitespace-only.
        B2B orders have a non-empty billing_company.
        """
        if not self.billing_company:
            return True
        return not self.billing_company.strip()

    @property
    def is_ready(self) -> bool:
        """True als order klaar is (afhaal of verzending)."""
        from core.constants import READY_STATUSES

        return self.status in READY_STATUSES

    @property
    def has_pending_modification(self) -> bool:
        """True als er een wijziging op Mollie-bijbetaling wacht (COMMIT_13)."""
        return self.pending_payment_id is not None

    # --- Convenience properties for VAT-inclusive display ---

    @property
    def total_excl_vat(self) -> Decimal:
        """
        Best-effort total excluding VAT.

        If total_tax is stored, we subtract it from total. Otherwise we assume
        total already represents the desired display amount and return it.
        """
        if self.total_tax is not None:
            return self.total - self.total_tax
        return self.total

    @property
    def vat_amount(self) -> Decimal:
        """Total VAT amount for this order (0 if unknown)."""
        return self.total_tax or Decimal("0.00")

    @property
    def total_incl_vat(self) -> Decimal:
        """
        Canonical total including VAT for display.

        Returns the order total (already includes VAT).
        """
        return self.total

    def recalculate_totals(self) -> None:
        """Herbereken order.total en order.total_tax via de centrale btw-module.

        Het order-TOTAAL komt per tarief over het totaal (``pricing.vat``, via
        ``compute_order_totals``), in dezelfde stand als de factuur, zodat
        order-bevestiging en factuur per constructie gelijk zijn. ``order.total``
        is incl btw, ``order.total_tax`` de per-tarief-btw. De per-regel
        ``total_tax`` blijft als grondslag/display op de OrderLine staan.
        Quantize voorkomt raw-precisie Decimals in het in-memory object.
        """
        from orders.services.order_vat import compute_order_totals

        cents = Decimal("0.01")
        _, total_vat, total_incl = compute_order_totals(self)
        self.total = total_incl.quantize(cents)
        self.total_tax = total_vat.quantize(cents)
        self.save(update_fields=["total", "total_tax", "updated_at"])

    @property
    def display_status(self) -> str:
        """Return a human-readable status label from STATUS_CHOICES."""
        for value, label in self.STATUS_CHOICES:
            if value == self.status:
                return str(label)
        return self.status.replace("-", " ").replace("_", " ").title()

    @property
    def is_refunded(self) -> bool:
        """Is er een Mollie refund uitgevoerd voor deze order?"""
        return self.refunded_at is not None

    @property
    def has_remark(self) -> bool:
        """Heeft deze order een niet-lege opmerking?"""
        return bool(self.notes and self.notes.strip())

    @property
    def remark_handled(self) -> bool:
        """Is de opmerking impliciet verwerkt (status voorbij processing)?"""
        return self.has_remark and self.status in ("completed", "cancelled")

    @property
    def payment_due_date(self) -> date | None:
        from datetime import timedelta

        if self.payment_term_days and self.created_at:
            return self.created_at.date() + timedelta(days=self.payment_term_days)
        return None

    # --- Effective billing/shipping addresses (fallback to Customer addresses) ---

    def get_effective_billing_address(self) -> dict[str, str]:
        """
        Return the effective billing address for this order as a dict.

        Priority:
        1) If Order.billing_* has any real data -> use Order fields
        2) Else, if Customer has a billing Address -> use that
        3) Else, return empty fields
        """
        from customers.models import Address  # local import to avoid circular

        def has_real_order_billing() -> bool:
            return bool(
                (self.billing_address_1 or "").strip()
                or (self.billing_postcode or "").strip()
                or (self.billing_city or "").strip()
                or (self.billing_company or "").strip()
            )

        if has_real_order_billing():
            return {
                "company": (self.billing_company or "").strip(),
                "first_name": "",
                "last_name": "",
                "email": (self.billing_email or "").strip(),
                "phone": (self.billing_phone or "").strip(),
                "address_1": (self.billing_address_1 or "").strip(),
                "address_2": (self.billing_address_2 or "").strip(),
                "postcode": (self.billing_postcode or "").strip(),
                "city": (self.billing_city or "").strip(),
                "country": (self.billing_country or "").strip(),
            }

        # Fallback to Customer billing address
        addr = None
        if self.customer_id:
            addr = (
                Address.objects.filter(
                    customer_id=self.customer_id,
                    kind=Address.KIND_BILLING,
                )
                .order_by("id")
                .first()
            )

        if addr:
            return {
                "company": (addr.company or "").strip(),
                "first_name": (addr.first_name or "").strip(),
                "last_name": (addr.last_name or "").strip(),
                "email": (addr.email or "").strip(),
                "phone": (addr.phone or "").strip(),
                "address_1": (addr.address_1 or "").strip(),
                "address_2": (addr.address_2 or "").strip(),
                "postcode": (addr.postcode or "").strip(),
                "city": (addr.city or "").strip(),
                "country": (addr.country or "").strip(),
            }

        # Empty fallback
        return {
            "company": "",
            "first_name": "",
            "last_name": "",
            "email": "",
            "phone": "",
            "address_1": "",
            "address_2": "",
            "postcode": "",
            "city": "",
            "country": "",
        }

    def get_effective_shipping_address(self) -> dict[str, str]:
        """
        Return the effective shipping address for this order as a dict.

        Priority:
        1) If Order.shipping_* has any real data -> use Order fields
        2) Else, if Customer has a shipping Address -> use that
        3) Else, return empty fields
        """
        from customers.models import Address  # local import to avoid circular

        def has_real_order_shipping() -> bool:
            return bool(
                (self.shipping_address_1 or "").strip()
                or (self.shipping_postcode or "").strip()
                or (self.shipping_city or "").strip()
                or (self.shipping_company or "").strip()
            )

        if has_real_order_shipping():
            first_name = ""
            last_name = ""
            # If shipping_name contains a space, we can optionally split it,
            # but for now keep it simple and leave first/last_name empty.
            return {
                "company": (self.shipping_company or "").strip(),
                "first_name": first_name,
                "last_name": last_name,
                "email": "",  # Verzendadres bevat geen e-mail
                "phone": "",  # Verzendadres bevat geen telefoon
                "address_1": (self.shipping_address_1 or "").strip(),
                "address_2": (self.shipping_address_2 or "").strip(),
                "postcode": (self.shipping_postcode or "").strip(),
                "city": (self.shipping_city or "").strip(),
                "country": (self.shipping_country or "").strip(),
            }

        # Fallback to Customer shipping address
        addr = None
        if self.customer_id:
            addr = (
                Address.objects.filter(
                    customer_id=self.customer_id,
                    kind=Address.KIND_SHIPPING,
                )
                .order_by("id")
                .first()
            )

        if addr:
            return {
                "company": (addr.company or "").strip(),
                "first_name": (addr.first_name or "").strip(),
                "last_name": (addr.last_name or "").strip(),
                "email": (addr.email or "").strip(),
                "phone": (addr.phone or "").strip(),
                "address_1": (addr.address_1 or "").strip(),
                "address_2": (addr.address_2 or "").strip(),
                "postcode": (addr.postcode or "").strip(),
                "city": (addr.city or "").strip(),
                "country": (addr.country or "").strip(),
            }

        # Empty fallback
        return {
            "company": "",
            "first_name": "",
            "last_name": "",
            "email": "",
            "phone": "",
            "address_1": "",
            "address_2": "",
            "postcode": "",
            "city": "",
            "country": "",
        }
