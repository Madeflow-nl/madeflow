from __future__ import annotations

from datetime import date
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction

from core.constants import MAX_ORDER_CUTOFF_DAYS
from core.managers import TenantQuerySet

INVOICE_FREQUENCY_CHOICES = [
    ("weekly", "Wekelijks"),
    ("biweekly", "Tweewekelijks"),
    ("monthly", "Maandelijks"),
    ("manual", "Handmatig"),
]


class CustomerAccount(models.Model):
    objects = TenantQuerySet.as_manager()

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="customeraccount")
    customer = models.OneToOneField("customers.Customer", on_delete=models.CASCADE)
    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    is_active = models.BooleanField(default=True)
    session_generation = models.UUIDField(default=uuid4, editable=False)
    allows_on_account = models.BooleanField(default=False)
    payment_term_days = models.PositiveIntegerField(default=30)
    reminder_days = models.JSONField(default=list, blank=True)  # [0..6], meerdere weekdagen
    auto_send_invoice = models.BooleanField(default=False)
    reminder_shown = models.BooleanField(default=False)
    reminder_unsubscribe_token = models.UUIDField(default=uuid4, unique=True)
    free_shipping_threshold_override = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Gratis verzending vanaf (override)",
        help_text="Overschrijft categorie-instelling. Leeg = categorie-instelling.",
    )
    minimum_order_amount_override = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Minimaal bestelbedrag (override)",
        help_text="Overschrijft categorie-instelling. Leeg = categorie-instelling.",
    )
    fulfilment_mode_override = models.CharField(
        max_length=30,
        choices=[
            ("", "Categorie-instelling"),
            ("pickup_only", "Alleen afhalen"),
            ("delivery_only", "Alleen bezorgen"),
            ("pickup_and_delivery", "Afhalen en bezorgen"),
        ],
        blank=True,
        default="",
        verbose_name="Bezorgmodus (override)",
        help_text="Overschrijft categorie bezorgmodus. Leeg = categorie-instelling.",
    )
    bezorgdag_kiezen_override = models.BooleanField(
        null=True,
        blank=True,
        default=None,
        verbose_name="Dag kiezen bij bezorgen (override)",
        help_text="Overschrijft categorie-instelling. Leeg = categorie-instelling.",
    )
    order_cutoff_days_override = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(MAX_ORDER_CUTOFF_DAYS)],
        verbose_name="Besteltijd dagen vooraf (override)",
        help_text="Overschrijft categorie-instelling. Leeg = categorie-instelling.",
    )

    # === Per-klant korting (bovenop de prijscategorie) ===
    discount_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Korting (%)",
        help_text="Persoonlijke korting bovenop de prijscategorie. Leeg = geen extra korting.",
    )
    discount_includes_options = models.BooleanField(
        default=False,
        verbose_name="Korting ook over opties",
    )
    discount_includes_shipping = models.BooleanField(
        default=False,
        verbose_name="Korting ook over verzending",
    )

    # === Toeslag kleine bestelling (docs/features/kleine-bestelling-toeslag.md) ===
    small_order_threshold = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="Toeslag onder aantal stuks",
        help_text="Bezorgbestelling met minder stuks krijgt de toeslag. Leeg = geen toeslag.",
    )
    small_order_fee = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Toeslag kleine bestelling (incl. btw)",
        help_text="Bedrag van de toeslag, nooit met klantkorting. Leeg = geen toeslag.",
    )

    # === Facturatiefrequentie ===
    invoice_frequency = models.CharField(
        max_length=20,
        choices=INVOICE_FREQUENCY_CHOICES,
        default="monthly",
    )
    last_invoiced_at = models.DateTimeField(null=True, blank=True)
    next_invoice_date = models.DateField(null=True, blank=True)

    consumer_welcome_sent_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "tenant"], name="unique_user_per_tenant"),
            models.UniqueConstraint(
                fields=["customer", "tenant"], name="unique_customer_per_tenant"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.customer} ({self.tenant})"

    @transaction.atomic
    def save(self, *args: Any, **kwargs: Any) -> None:
        # Detecteer frequentie-wissel voor herberekening next_invoice_date
        if self.pk:
            try:
                # tenant-unscoped: eigen pk-reload in save()
                old = CustomerAccount.objects.select_for_update().get(pk=self.pk)
                fields = kwargs.get("update_fields")
                revoke = (fields is None or "is_active" in fields) and not self.is_active
                for field in ("user", "tenant"):
                    revoke |= (fields is None or field in fields) and (
                        getattr(old, f"{field}_id") != getattr(self, f"{field}_id")
                    )
                self.session_generation = uuid4() if revoke else old.session_generation
                if fields is not None and revoke:
                    kwargs["update_fields"] = {*fields, "session_generation"}
                old_freq = old.invoice_frequency
            except CustomerAccount.DoesNotExist:
                self.session_generation = uuid4()
                old_freq = None
        else:
            old_freq = None

        new_freq = self.invoice_frequency

        if old_freq is not None and old_freq != new_freq:
            from orders.services.invoice_schedule import calculate_next_invoice_date

            if new_freq == "manual":
                self.next_invoice_date = None
            elif self.next_invoice_date is None or self.next_invoice_date <= date.today():
                # Geen bewust gekozen toekomstige datum -> default vanaf de
                # tenant-factuurdag. Een toekomstige custom datum (volg-mijn-datum)
                # blijft behouden bij een frequentie-wissel.
                self.next_invoice_date = calculate_next_invoice_date(
                    new_freq, self.tenant.invoice_day_of_week
                )

        if not self.reminder_unsubscribe_token:
            self.reminder_unsubscribe_token = uuid4()

        super().save(*args, **kwargs)


class TotpRecoveryCode(models.Model):
    """Eenmalige herstelcode voor TOTP-2FA (gehasht opgeslagen).

    Vangnet als de gebruiker zijn Authenticator-telefoon kwijt is. De code zelf
    wordt nooit plat opgeslagen (``make_password``); ``used_at`` markeert verbruik
    (eenmalig) en blijft staan als audit-spoor. Hangt aan de user, niet aan een
    tenant: lookups altijd op ``user=`` zodat codes nooit cross-user lekken.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="totp_recovery_codes")
    code_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "used_at"])]

    def __str__(self) -> str:
        status = "gebruikt" if self.used_at else "ongebruikt"
        return f"Herstelcode {self.user_id} ({status})"


class UserSecurityState(models.Model):
    """Globale intrekkingsgeneratie; bevat geen credentials of tenantgegevens."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="security_state")
    generation = models.UUIDField(default=uuid4, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
