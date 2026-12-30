"""
Payment models for tracking Mollie payment lifecycle.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.managers import TenantQuerySet
from core.model_fields import EncryptedCharField
from payments.models_mandate import DirectDebitMandate
from payments.models_pin_attempt import PinAttemptEvent, PinAttemptEventImmutable
from payments.models_pin_receipt import PinReceipt, PinReceiptImmutable
from payments.payment_target import payment_tenant

# DirectDebitMandate leeft in een eigen module (dit bestand zit tegen de 400 regels
# aan) maar hoort bij de payments-app: de re-export houdt
# `from payments.models import DirectDebitMandate` werkend en registreert het model.
__all__ = [
    "HAS_PROVIDER_REFERENCE_Q",
    "DirectDebitMandate",
    "PinAttemptEvent",
    "PinAttemptEventImmutable",
    "PinReceipt",
    "PinReceiptImmutable",
    "MolliePayout",
    "MollieTerminal",
    "Payment",
    "Refund",
    "TenantPaymentSettings",
]


# Eén bron voor "levende betaalintentie" (BTR-2026-0009). De unieke constraint per
# order hieronder en `terminal_busy` in payments/services_terminal_intent.py delen
# deze Q, zodat een uitzondering nooit in de ene laag wel en in de andere niet geldt
# (bewaakt door payments/tests_pos_intent_contract.py).
# - status pending: een afgeronde, mislukte of verlopen intentie blokkeert niets meer;
# - provider_creation_status gevuld: legacybetalingen kennen geen intentie;
# - pos_set_aside_at leeg: een opzijgezette pinpoging heeft geen tijdvenster dat hem
#   ooit laat vervallen en zou een bestelling anders permanent onpinbaar maken
#   (dezelfde regel als de oude grendel in create_pos_payment). Alleen POS zet dit veld.
# Het POS-tijdvenster hoort hier bewust niet bij: een constraint kan geen tijd zien.
LIVE_PAYMENT_INTENT_Q = models.Q(status="pending", pos_set_aside_at__isnull=True) & ~models.Q(
    provider_creation_status=""
)


# Eén bron voor "deze pinbetaling is bij een aanbieder bekend" (ADR-0020). Mollie houdt zijn
# eigen kolom, elke volgende aanbieder het neutrale kenmerk. De pinpaden van de kassa zoeken
# hiermee een lopende pin; een rij zonder enig kenmerk (gereserveerd, of een wees) valt af,
# zodat ``.first()`` er nooit een verkiest boven een rij die wel na te vragen is.
HAS_PROVIDER_REFERENCE_Q = (
    models.Q(mollie_payment_id__isnull=False) & ~models.Q(mollie_payment_id="")
) | ~models.Q(pos_reference="")


class Payment(models.Model):
    """
    Tracks a payment attempt for an order or an invoice.

    Each target can have multiple payments (e.g., failed attempt followed
    by successful retry). The mollie_payment_id is set when the payment
    is created at Mollie, not at model creation time.

    Een Payment hoort bij precies een doel: een ``order`` (webshop, kassa,
    betaalverzoek) of een ``invoice`` (bitcoin-betaling van een factuur via de
    publieke betaalpagina). De CheckConstraint is het fail-closed vangnet op elk
    schrijfpad; ``payments.payment_target.payment_tenant`` resolvet de tenant
    zonder aan te nemen welk van de twee gevuld is.
    """

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("failed", "Failed"),
        ("cancelled", "Cancelled"),
        ("expired", "Expired"),
        ("refunded", "Refunded"),
    ]

    PROVIDER_CREATION_RESERVED = "reserved"
    PROVIDER_CREATION_SUBMITTED = "submitted"
    PROVIDER_CREATION_AMBIGUOUS = "ambiguous"
    PROVIDER_CREATION_REJECTED = "rejected"
    PROVIDER_CREATION_CHOICES = [
        (PROVIDER_CREATION_RESERVED, "Lokaal gereserveerd"),
        (PROVIDER_CREATION_SUBMITTED, "Door provider ontvangen"),
        (PROVIDER_CREATION_AMBIGUOUS, "Provideruitkomst onbekend"),
        (PROVIDER_CREATION_REJECTED, "Definitief afgewezen"),
    ]

    intent_tenant_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Tenant-id-snapshot voor nieuwe providerintenties; legacybetalingen zijn leeg.",
    )

    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="payments",
        null=True,
        blank=True,
        help_text="De order waar deze betaling bij hoort. Leeg bij een factuurbetaling.",
    )
    invoice = models.ForeignKey(
        "orders.Invoice",
        on_delete=models.CASCADE,
        related_name="payments",
        null=True,
        blank=True,
        help_text="De factuur waar deze betaling bij hoort. Leeg bij een orderbetaling.",
    )
    mollie_payment_id = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        null=True,
        db_index=True,
        help_text="Mollie payment ID (e.g., tr_WDqYoR5xkh). Set after creation at Mollie.",
    )
    btcpay_invoice_id = models.CharField(
        max_length=64,
        unique=True,
        blank=True,
        null=True,
        db_index=True,
        help_text=(
            "BTCPay Server invoice ID. Gezet na aanmaken van de invoice op de "
            "BTCPay-node; leeg voor Mollie-/kassa-betalingen."
        ),
    )
    # Het neutrale kenmerk van een pinbetaling (ADR-0020 regel 6). Mollie houdt
    # ``mollie_payment_id``; elke volgende aanbieder gebruikt dit paar. De default staat
    # ook in de database zelf, zodat de vorige versie op dit schema blijft draaien.
    POS_REFERENCE_FIELD = "pos_reference"
    pos_provider = models.CharField(
        max_length=20,
        blank=True,
        default="",
        db_default="",
        help_text="Aanbieder van de pinbetaling als die het neutrale kenmerk gebruikt; anders leeg.",
    )
    pos_reference = models.CharField(
        max_length=100,
        blank=True,
        default="",
        db_default="",
        help_text="Kenmerk van de betaling bij de aanbieder in ``pos_provider``; anders leeg.",
    )
    # Pin Vandaag ondertekent zijn callback niet; het adres krijgt per betaling een eigen
    # willekeurig geheim. Alleen de hash staat hier, zodat een gelekte database geen
    # bruikbare callback-adressen geeft (docs/features/pinvandaag-pinterminal.md).
    pos_callback_secret_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_default="",
        db_index=True,
        help_text="SHA-256 van het callback-geheim van deze pinbetaling; anders leeg.",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
        help_text="Current payment status",
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Payment amount in EUR",
    )
    # Een bijbetaling op een orderwijziging zet een onbetaalde bestelling nooit in
    # productie; alleen een bestellingsbetaling doet dat (BakteamROOD okt 2026,
    # BTR-2026-0001). Bestaande rijen zijn bestellingsbetalingen.
    PURPOSE_ORDER = "order"
    PURPOSE_MODIFICATION = "modification"
    PURPOSE_CHOICES = [
        (PURPOSE_ORDER, "Bestelling"),
        (PURPOSE_MODIFICATION, "Bijbetaling op wijziging"),
    ]
    purpose = models.CharField(
        max_length=20,
        choices=PURPOSE_CHOICES,
        default=PURPOSE_ORDER,
        help_text="Waar de betaling voor is: de bestelling zelf of een bijbetaling op een wijziging.",
    )
    method = models.CharField(
        max_length=50,
        blank=True,
        help_text='Payment method (e.g., "ideal", "bancontact", "creditcard")',
    )
    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the payment was confirmed as paid",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw Mollie response data for debugging and auditing",
    )
    direct_debit_mandate = models.ForeignKey(
        "payments.DirectDebitMandate",
        on_delete=models.SET_NULL,
        related_name="charges",
        null=True,
        blank=True,
        help_text=(
            "De machtiging waarmee deze betaling is afgeschreven. Alleen gevuld bij "
            "een automatische incasso. Vastgelegd bij het aanmaken, want achteraf "
            "is het niet meer af te leiden: de klant kan intussen een nieuwe "
            "machtiging hebben afgegeven, en dan zou een late webhook die verse "
            "machtiging intrekken."
        ),
    )
    idempotency_key = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        db_index=True,
        help_text=(
            "Sleutel van de poging die deze betaling aanmaakte, zodat een herhaalde "
            "aanroep (dubbelklik/retry) dezelfde betaling teruggeeft. Een eigen veld "
            "en niet `metadata`: dat veld wordt bij elke webhookverwerking volledig "
            "overschreven (payments/services.py, process_webhook)."
        ),
    )
    provider_creation_status = models.CharField(
        max_length=16,
        choices=PROVIDER_CREATION_CHOICES,
        blank=True,
        default="",
        db_index=True,
        help_text="Lokale toestand van de providercreatie; leeg voor legacybetalingen.",
    )
    pos_set_aside_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer de kassier deze pinpoging opzij zette. Leeg = niet opzij gezet. "
            "De betaling blijft bewust op `pending` staan zodat de webhook hem alsnog "
            "kan afronden als er tegen de verwachting in toch geld binnenkomt; deze "
            "markering zegt alleen dat de kassa er niet meer op wacht. Een eigen veld "
            "en niet `metadata`, want dat wordt door de webhook overschreven."
        ),
    )
    pos_needs_human_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer de aanbieder meldde dat hij de uitkomst van deze pinbetaling zelf niet "
            "weet (niet bevestigd). Leeg = niet aan de orde. De betaling blijft `pending` en "
            "gaat opzij: een late 'betaald' kan nog landen, en niets is als betaald geboekt."
        ),
    )
    # De laatste melding van de terminal voor de kassier ("bied de kaart aan"). Alleen de
    # laatste telt; het volgnummer bewaakt dat een oudere melding een nieuwere niet
    # overschrijft. Tekst van buiten: als platte tekst tonen.
    pos_terminal_message = models.CharField(max_length=255, blank=True, default="", db_default="")
    pos_terminal_message_number = models.PositiveIntegerField(default=0, db_default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["order"]),
            models.Index(fields=["invoice"]),
            models.Index(fields=["mollie_payment_id"]),
        ]
        constraints = [
            # Fail-closed vangnet (ADR-0002 regel 2): geldt op elk schrijfpad
            # (service, shell, bulk, raw), niet alleen de buitendeur. Zonder
            # doel is de tenant niet te resolven; met twee doelen is niet te
            # zeggen wat er betaald is.
            models.CheckConstraint(
                condition=(
                    models.Q(order__isnull=False, invoice__isnull=True)
                    | models.Q(order__isnull=True, invoice__isnull=False)
                ),
                name="payment_exactly_one_target",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(provider_creation_status="")
                    | (
                        models.Q(intent_tenant_id__isnull=False, idempotency_key__isnull=False)
                        & ~models.Q(idempotency_key="")
                    )
                ),
                name="payment_intent_has_tenant_and_key",
            ),
            models.UniqueConstraint(
                fields=["intent_tenant_id", "idempotency_key"],
                condition=(
                    models.Q(intent_tenant_id__isnull=False, idempotency_key__isnull=False)
                    & ~models.Q(provider_creation_status="")
                ),
                name="unique_payment_intent_key_per_tenant",
            ),
            models.UniqueConstraint(
                fields=["intent_tenant_id", "order"],
                condition=models.Q(order__isnull=False) & LIVE_PAYMENT_INTENT_Q,
                name="unique_live_payment_intent_per_order",
            ),
            models.UniqueConstraint(
                fields=["intent_tenant_id", "invoice"],
                condition=(
                    models.Q(invoice__isnull=False, status="pending")
                    & ~models.Q(provider_creation_status="")
                ),
                name="unique_live_payment_intent_per_invoice",
            ),
            # Een kenmerk is van één betaling bij één aanbieder; dit is ook de index
            # waarop een melding van de aanbieder zijn betaling terugvindt.
            models.UniqueConstraint(
                fields=["pos_provider", "pos_reference"],
                condition=~models.Q(pos_reference=""),
                name="unique_pos_reference_per_provider",
            ),
            # Zonder aanbieder is niet te zeggen van wie een kenmerk is (fail-closed).
            models.CheckConstraint(
                condition=models.Q(pos_reference="") | ~models.Q(pos_provider=""),
                name="payment_pos_reference_has_provider",
            ),
        ]

    def __str__(self) -> str:
        mollie_id = self.mollie_payment_id or "no-mollie-id"
        return f"Payment {mollie_id} — €{self.amount} ({self.status})"


class Refund(models.Model):
    """
    Local mirror of a Mollie refund. Eén Refund-record per Mollie-refund-resource.

    Optie B (zie ``docs/features/mollie-refund.md``): de Refund-record is de single
    source of truth voor "wat is teruggestort". ``Payment.status`` blijft ``paid``
    ook na een succesvolle refund. ``Order.refunded_at`` is een afgeleide
    indicator op order-niveau, gezet door de webhook-handler.

    Choices volgen Mollie's spelling (``canceled`` met één 'l').
    """

    STATUS_QUEUED = "queued"
    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_REFUNDED = "refunded"
    STATUS_FAILED = "failed"
    STATUS_CANCELED = "canceled"

    STATUS_CHOICES = [
        (STATUS_QUEUED, "Queued"),
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_REFUNDED, "Refunded"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELED, "Canceled"),
    ]

    TERMINAL_STATUSES = frozenset([STATUS_REFUNDED, STATUS_FAILED, STATUS_CANCELED])

    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="refunds",
        help_text="The Payment record this refund belongs to.",
    )
    credit_note = models.ForeignKey(
        "orders.Invoice",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="credit_refunds",
        help_text="Creditfactuur waarvoor deze refund is gestart. Zo'n refund raakt de order nooit.",
    )
    mollie_refund_id = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        null=True,
        db_index=True,
        help_text="Mollie refund ID (e.g., re_U37iSQKcJP). Set after creation at Mollie.",
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Refund amount in EUR.",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_QUEUED,
        db_index=True,
        help_text="Current refund status (Mollie spelling).",
    )
    reason = models.CharField(
        max_length=255,
        blank=True,
        help_text="Reason as passed to Mollie (description field).",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Refund metadata: idempotency_key (UUID), raw Mollie response, errors.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["payment"]),
        ]

    def __str__(self) -> str:
        mollie_id = self.mollie_refund_id or "no-mollie-id"
        return f"Refund {mollie_id} — €{self.amount} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        return self.status in self.TERMINAL_STATUSES

    # Lees metadata-vlaggen in Python: ``exclude(metadata__vlag=True)`` sluit in SQL
    # ook rijen zonder die sleutel uit (vergelijking met NULL), en dat zijn er de meeste.
    @property
    def is_waiting(self) -> bool:
        return self.status == self.STATUS_QUEUED and bool(
            (self.metadata or {}).get("waiting_for_active_refund")
        )

    @property
    def is_refused_outside_madeflow(self) -> bool:
        return bool((self.metadata or {}).get("refused_outside_madeflow"))

    def clean(self) -> None:
        """Een credit-refund hoort bij een creditfactuur van dezelfde tenant als de betaling."""
        super().clean()
        credit_note = self.credit_note
        if credit_note is None:
            return
        if credit_note.tenant_id != payment_tenant(self.payment).pk:
            raise ValidationError(
                {"credit_note": "Creditfactuur en betaling horen bij verschillende bakkerijen."}
            )
        if not credit_note.is_credit_note:
            raise ValidationError({"credit_note": "Deze factuur is geen creditfactuur."})


class TenantPaymentSettings(models.Model):
    """Per-tenant betaalinstellingen.

    Vandaag één veld (`min_online_payment_amount`); meer komen later. Wordt
    auto-aangemaakt door de post_save signal in `payments/signals.py` zodat
    elke tenant gegarandeerd een settings-record heeft (default €5,00).

    PLAN_ORDER_WIJZIGING beslissing 11: bedrag waaronder een wijziging via
    "betalen bij ophalen" mag, om Mollie-transactiekosten op kleine deltas
    te voorkomen.
    """

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="payment_settings",
    )
    min_online_payment_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("5.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=(
            "Onder dit bedrag betaalt de klant bij ophalen ipv direct online. "
            "Voorkomt Mollie-transactiekosten op kleine wijzigingen."
        ),
    )
    mollie_settlements_token = EncryptedCharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Mollie organization access token (Advanced access token met scope "
            "settlements.read) voor het ophalen van uitbetalingen. Leeg = geen "
            "payout-reconciliatie. NIET de betaal-API-key (die werkt niet voor settlements)."
        ),
    )
    ccv_api_key = EncryptedCharField(
        max_length=255,
        blank=True,
        default="",
        db_default="",
        help_text=(
            "Eigen CCV-sleutel van deze bakkerij voor de pinterminal. Leeg = geen CCV; er "
            "wordt nooit teruggevallen op een sleutel van het platform."
        ),
    )
    ccv_api_key_checked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer CCV deze sleutel voor het laatst heeft aangenomen. Leeg = geen sleutel.",
    )
    pinvandaag_api_key = EncryptedCharField(
        max_length=255,
        blank=True,
        default="",
        db_default="",
        help_text=(
            "Eigen Pin Vandaag-sleutel van deze bakkerij (uit PinPortal) voor de pinterminal. "
            "Leeg = geen Pin Vandaag; er wordt nooit teruggevallen op een andere sleutel."
        ),
    )
    pinvandaag_api_key_checked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer Pin Vandaag deze sleutel voor het laatst heeft aangenomen. "
            "Leeg = geen sleutel."
        ),
    )

    # Mollie Connect (OAuth) voor settlements. Gevoelige waarden in
    # mollie_oauth_credentials zijn enc::-versleuteld via
    # core.services.encrypted_credentials. De platte status/last_error/last_sync_at
    # laten de koppel-card renderen zonder de versleutelde dict te ontsleutelen.
    MOLLIE_OAUTH_STATUS_NONE = ""
    MOLLIE_OAUTH_STATUS_CONNECTED = "connected"
    MOLLIE_OAUTH_STATUS_ERROR = "error"
    MOLLIE_OAUTH_STATUS_CHOICES = [
        (MOLLIE_OAUTH_STATUS_NONE, "Niet gekoppeld"),
        (MOLLIE_OAUTH_STATUS_CONNECTED, "Gekoppeld"),
        (MOLLIE_OAUTH_STATUS_ERROR, "Fout"),
    ]
    mollie_oauth_credentials = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Mollie OAuth-tokens (access/refresh/expires_at). Gevoelige waarden "
            "enc::-versleuteld via core.services.encrypted_credentials. Leeg = "
            "niet via OAuth gekoppeld."
        ),
    )
    mollie_oauth_status = models.CharField(
        max_length=20,
        choices=MOLLIE_OAUTH_STATUS_CHOICES,
        default=MOLLIE_OAUTH_STATUS_NONE,
        blank=True,
        help_text="Koppel-status voor de card; los van de versleutelde credentials.",
    )
    mollie_oauth_last_error = models.TextField(
        blank=True,
        default="",
        help_text="Vertaalde foutreden bij een mislukte koppeling/sync (voor de UI).",
    )
    mollie_oauth_last_sync_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip van de laatste succesvolle settlements-ophaal via OAuth.",
    )

    # BTCPay Server (bitcoin-betaalmethode). Per tenant een eigen store met
    # eigen xpub op de BTCPay-node; MadeFlow zit nergens tussen het geld.
    # Alle vier gevuld = gekoppeld (zie btcpay_configured).
    btcpay_server_url = models.URLField(
        blank=True,
        default="",
        help_text=(
            "Publieke basis-URL van de BTCPay Server (bv. https://btcpay.example.nl). "
            "Leeg = geen bitcoin-koppeling."
        ),
    )
    btcpay_store_id = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="BTCPay store-ID van de eigen store van deze tenant.",
    )
    btcpay_api_key = EncryptedCharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Store-scoped BTCPay Greenfield API-key (versleuteld opgeslagen). "
            "Alleen invoice-rechten op de eigen store."
        ),
    )
    btcpay_webhook_secret = EncryptedCharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Webhook-secret voor HMAC-verificatie van BTCPay-webhooks (versleuteld opgeslagen)."
        ),
    )
    btcpay_lightning_api_key = EncryptedCharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Optionele TWEEDE BTCPay-sleutel, alleen om de ontvangstruimte van het "
            "Lightning-kanaal uit te lezen (versleuteld opgeslagen). Bewust apart van "
            "de koppelsleutel: die houdt zo alleen invoice-rechten, en deze is in te "
            "trekken zonder de betalingen te breken. Wordt uitsluitend door de cron "
            "gebruikt, nooit vanuit een webrequest. Leeg = geen meting, geen alarm."
        ),
    )
    btcpay_inbound_sats = models.BigIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Laatst gemeten Lightning-ontvangstruimte in satoshi, gevuld door de "
            "reconcile-cron. Leesbron voor de kassa, die zo geen node hoeft te "
            "pingen tijdens het afrekenen. NULL = nooit gemeten."
        ),
    )
    btcpay_inbound_checked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de ontvangstruimte voor het laatst gemeten is.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Tenant payment settings"
        verbose_name_plural = "Tenant payment settings"

    def __str__(self) -> str:
        return f"PaymentSettings({self.tenant_id}, min=€{self.min_online_payment_amount})"

    @property
    def btcpay_configured(self) -> bool:
        """Single source of truth voor "BTCPay-koppeling compleet".

        Fail-closed: alle vier velden moeten gevuld zijn; elke lege waarde
        betekent niet-gekoppeld.
        """
        return bool(
            self.btcpay_server_url
            and self.btcpay_store_id
            and self.btcpay_api_key
            and self.btcpay_webhook_secret
        )


class MolliePayout(models.Model):
    """Lokale spiegel van een Mollie-uitbetaling (settlement).

    Eén record per Mollie-settlement, gevuld door de nachtelijke ophaal-service
    (COMMIT_6). Read-only mirror richting Mollie; classificatie en aansluiting
    (sluit / bijzonderheden / onverklaard) komen additief in COMMIT_7. Geen
    secrets in dit model; bedragen in EUR. Zie ``docs/features/reconciliatie.md``.
    """

    objects = TenantQuerySet.as_manager()

    STATUS_OPEN = "open"
    STATUS_PENDING = "pending"
    STATUS_PAIDOUT = "paidout"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open"),
        (STATUS_PENDING, "Onderweg"),
        (STATUS_PAIDOUT, "Uitbetaald"),
        (STATUS_FAILED, "Mislukt"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.PROTECT,
        related_name="mollie_payouts",
    )
    settlement_id = models.CharField(
        max_length=64,
        db_index=True,
        help_text="Mollie settlement-id (bv. stl_jDk30akdN).",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        db_index=True,
        help_text="Mollie-settlement-status (Mollie-spelling).",
    )
    settled_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer Mollie uitbetaalde (paidout); leeg zolang open/pending.",
    )
    gross_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Brutobedrag van de settlement (EUR).",
    )
    cost_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Mollie-kosten in de settlement (EUR).",
    )
    net_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Nettobedrag dat op de bank kwam (EUR).",
    )
    periods = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Begrensde settlement-breakdown per periode: alleen de revenue/cost-regels "
            "die de aansluiting nodig heeft, geen volledige Mollie-API-dump."
        ),
    )
    fetched_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer dit record voor het laatst is opgehaald/bijgewerkt.",
    )

    # --- Aansluiting (COMMIT_7): de vastgelegde drie-statussen-lat ---
    RECON_ONDERWEG = "onderweg"
    RECON_SLUIT = "sluit"
    RECON_BIJZONDERHEDEN = "bijzonderheden"
    RECON_ONVERKLAARD = "onverklaard"
    RECON_CHOICES = [
        (RECON_ONDERWEG, "Onderweg"),
        (RECON_SLUIT, "Sluit"),
        (RECON_BIJZONDERHEDEN, "Sluit met bijzonderheden"),
        (RECON_ONVERKLAARD, "Onverklaard verschil"),
    ]
    reconciliation_status = models.CharField(
        max_length=20,
        choices=RECON_CHOICES,
        default=RECON_ONDERWEG,
        db_index=True,
        help_text="Aansluit-oordeel volgens de vastgelegde lat. De nachtrun is de enige schrijver.",
    )
    explained_lines = models.JSONField(
        default=dict,
        blank=True,
        help_text="Verklaarde regels per soort (buiten_periode/refunds/chargebacks/kosten), bedrag in EUR.",
    )
    unexplained_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Restverschil dat niet verklaard kon worden (EUR). 0,00 bij sluit/bijzonderheden.",
    )
    classified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de aansluiting voor het laatst berekend is.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-settled_at", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "settlement_id"],
                name="unique_mollie_payout_per_tenant",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["tenant", "reconciliation_status"]),
        ]

    def __str__(self) -> str:
        return f"MolliePayout {self.settlement_id} - EUR {self.net_amount} ({self.status})"


class MollieTerminal(models.Model):
    """Lokale vastlegging van een aan een locatie gekoppelde Mollie-terminal.

    Een rij ontstaat pas bij het koppelen (COMMIT_4): de bakker bindt een bij
    Mollie ontdekte terminal aan een ``PickupLocation``. Meerdere terminals per
    locatie zijn toegestaan. Discovery (COMMIT_3) maakt geen rijen aan; die
    werkt alleen ``last_status``/``last_seen_at`` op bestaande rijen bij. Een
    terminal die bij Mollie bestaat maar nog geen rij heeft = de UI-staat
    "niet-gekoppeld".

    Geen secrets in dit model (de eigen Mollie live-key leeft op de tenant). Zie
    ``docs/features/mollie-pinterminal.md``.
    """

    objects = TenantQuerySet.as_manager()

    MODE_TEST = "test"
    MODE_LIVE = "live"
    MODE_CHOICES = [
        (MODE_TEST, "Test"),
        (MODE_LIVE, "Live"),
    ]

    # Aanbieder van deze terminal (ADR-0020). Een keuze hier is nog geen stekker: zonder
    # stekker in ``payments/terminal_providers.py`` blijft het een configuratiefout.
    PROVIDER_MOLLIE = "mollie"
    PROVIDER_CCV = "ccv"
    PROVIDER_PINVANDAAG = "pinvandaag"
    PROVIDER_CHOICES = [
        (PROVIDER_MOLLIE, "Mollie"),
        (PROVIDER_CCV, "CCV"),
        (PROVIDER_PINVANDAAG, "Pin Vandaag"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="mollie_terminals",
    )
    provider = models.CharField(
        max_length=20,
        choices=PROVIDER_CHOICES,
        default=PROVIDER_MOLLIE,
        # Ook een default in de database zelf: draait na een mislukte uitrol de vorige
        # versie weer, dan kan die nog steeds een terminal koppelen zonder dit veld te kennen.
        db_default=PROVIDER_MOLLIE,
        help_text="Betaalaanbieder die deze terminal aanstuurt.",
    )
    location = models.ForeignKey(
        "orders.PickupLocation",
        on_delete=models.CASCADE,
        related_name="mollie_terminals",
        help_text="De locatie waaraan deze terminal hangt (meerdere per locatie toegestaan).",
    )
    mollie_terminal_id = models.CharField(
        max_length=64,
        db_index=True,
        help_text=(
            "Terminal-id bij de aanbieder (Mollie: term_7MgL4wea...). Uniek per tenant "
            "en aanbieder."
        ),
    )
    # Wat CCV nodig heeft om de terminal te vinden; leeg bij elke andere aanbieder.
    management_system_id = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_default="",
        help_text="CCV: het managementsysteem-id van de terminal, zoals door CCV toegekend.",
    )
    ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="CCV: ip-adres van de terminal; alleen nodig als de browser hem wakker maakt.",
    )
    port = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(65535)],
        help_text="CCV: poort van de terminal; alleen nodig als de browser hem wakker maakt.",
    )
    # Tap to Pay op het toestel zelf (PLAN_KASSA_HANDHELD C17): de CCV SoftPOS-app, geopend
    # via een deeplink. Het terminal-ID is dan dat van de SoftPOS-installatie op één toestel.
    softpos = models.BooleanField(
        default=False,
        db_default=False,
        help_text="CCV: SoftPOS (kaart tegen het toestel zelf) in plaats van een losse terminal.",
    )
    label = models.CharField(
        max_length=200,
        blank=True,
        help_text="Door de bakker herkenbare naam voor deze terminal.",
    )
    brand = models.CharField(
        max_length=100,
        blank=True,
        help_text="Merk van de terminal uit Mollie (bv. PAX).",
    )
    model_naam = models.CharField(
        max_length=100,
        blank=True,
        help_text="Model van de terminal uit Mollie (bv. A920).",
    )
    mode = models.CharField(
        max_length=10,
        choices=MODE_CHOICES,
        default=MODE_LIVE,
        help_text="Mollie-modus van de terminal (test of live).",
    )
    last_status = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Laatst bekende Mollie-status (display-only, Mollie-spelling).",
    )
    last_seen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Tijdstip van de laatste discovery-sync met Mollie.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["location__name", "label", "mollie_terminal_id"]
        constraints = [
            # Twee aanbieders kunnen hetzelfde id uitgeven; binnen één aanbieder niet.
            models.UniqueConstraint(
                fields=["tenant", "provider", "mollie_terminal_id"],
                name="unique_terminal_per_tenant_and_provider",
            ),
            # Een Pin Vandaag-terminal hoort bij precies één klant: dezelfde terminal bij twee
            # bakkerijen zou de laatste transactie van de ene aan de andere tonen.
            models.UniqueConstraint(
                fields=["provider", "mollie_terminal_id"],
                condition=models.Q(provider="pinvandaag"),
                name="unique_pinvandaag_terminal_over_tenants",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "location"]),
        ]

    def __str__(self) -> str:
        naam = self.label or self.mollie_terminal_id
        return f"MollieTerminal {naam} ({self.mode})"
