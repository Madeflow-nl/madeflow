"""
Customer and pricing models.
"""

from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import models
from django.db.models import Count, DecimalField, IntegerField, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce, Lower, Trim
from django.utils import timezone

from core.language_policy import LANGUAGE_CHOICES
from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from core.models import Tenant


class CustomerQuerySet(TenantQuerySet):
    """Custom queryset with balance annotation support."""

    def with_balance(self, tenant: Tenant) -> Any:
        """Annotate customers with outstanding_amount and overdue_invoice_count.

        Uses Invoice.total_incl_vat (not Order.total) so credit notes with
        negative amounts are automatically included in the sum.

        Deduplication: when one invoice has multiple orders, each invoice
        is counted exactly once by filtering to the minimum order ID per
        invoice (single-level OuterRef, no nesting issues).
        """
        from orders.models import Invoice, Order

        today = timezone.localdate()

        # Subquery: minimum order ID for a given invoice — used to deduplicate
        # when one invoice has multiple orders linked to the same customer.
        _min_order_for_invoice = Subquery(
            # tenant-unscoped: gecorreleerd aan tenant-gefilterde outer invoice
            Order.objects.filter(invoice_id=OuterRef("invoice_id"))
            .order_by("id")
            .values("id")[:1]
        )

        # outstanding_amount: sum of unpaid invoice totals via Order→Invoice join.
        # Each invoice counted once (pk = min order for that invoice).
        outstanding_subquery = Subquery(
            # tenant-unscoped: filtert al op invoice__tenant=tenant
            Order.objects.filter(
                customer_id=OuterRef("pk"),
                invoice__isnull=False,
                invoice__is_paid=False,
                invoice__tenant=tenant,
                pk=_min_order_for_invoice,
            )
            .values("customer_id")
            .annotate(total=Sum("invoice__total_incl_vat"))
            .values("total")[:1],
            output_field=DecimalField(),
        )

        # overdue_invoice_count: distinct unpaid non-credit invoices past due_date.
        # Count(distinct=True) handles deduplication correctly for counting.
        overdue_subquery = Subquery(
            Invoice.objects.filter(
                orders__customer=OuterRef("pk"),
                tenant=tenant,
                is_paid=False,
                due_date__lt=today,
                is_credit_note=False,
            )
            .values("orders__customer")
            .annotate(cnt=Count("pk", distinct=True))
            .values("cnt")[:1],
            output_field=IntegerField(),
        )

        return self.annotate(
            outstanding_amount=Coalesce(
                outstanding_subquery, Decimal("0"), output_field=DecimalField()
            ),
            overdue_invoice_count=Coalesce(overdue_subquery, 0, output_field=IntegerField()),
        )


class Customer(models.Model):
    """
    Represents a customer in the bakery domain.
    """

    objects = CustomerQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="customers",
    )
    name = models.CharField(max_length=200)
    language_preference = models.CharField(
        max_length=2, choices=LANGUAGE_CHOICES, blank=True, default="", editable=False
    )
    email = models.EmailField(max_length=255, validators=[EmailValidator()], blank=True)
    phone = models.CharField(max_length=50, blank=True)
    note = models.TextField(blank=True)
    company_name = models.CharField(max_length=255, blank=True)
    vat_id = models.CharField(max_length=50, blank=True)
    kvk_number = models.CharField(max_length=20, blank=True)
    is_system = models.BooleanField(
        default=False,
        help_text="Systeemklant (bijv. toonbankverkoop). Niet tonen in klantenlijst.",
    )
    # Welke systeemklant: de ene toonbankklant per bakkerij, of de klant van een
    # eigen verkooppunt (een per punt). Alleen betekenisvol als ``is_system``
    # waar is; gewone klanten houden de standaard en geen formulier zet dit veld.
    system_kind = models.CharField(
        max_length=10,
        choices=[("counter", "Toonbank"), ("intern", "Eigen verkooppunt")],
        default="counter",
        db_default="counter",
        editable=False,
    )
    eigen_verkooppunt = models.ForeignKey(
        "orders.PickupLocation",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        editable=False,
        related_name="systeemklanten",
        help_text="Het eigen verkooppunt waar deze systeemklant voor staat.",
    )
    price_category = models.ForeignKey(
        "products.PriceCategory",
        on_delete=models.PROTECT,
        help_text="Prijscategorie voor deze klant.",
    )
    is_archived = models.BooleanField(
        default=False,
        help_text="Gearchiveerde klanten worden niet getoond in de klantenlijst.",
    )
    email_invalid = models.BooleanField(default=False)
    email_invalid_reason = models.CharField(max_length=255, blank=True)
    email_invalid_at = models.DateTimeField(null=True, blank=True)

    baking_reminder_enabled = models.BooleanField(
        default=True,
        help_text="Klant wil bakherinneringen ontvangen.",
    )
    review_request_enabled = models.BooleanField(
        default=True,
        help_text="Klant wil review-verzoeken ontvangen.",
    )
    monthly_update_enabled = models.BooleanField(
        default=True,
        help_text=(
            "Klant wil het maandelijkse bericht over de bakkerij ontvangen. "
            "Gezet bij het aanmaken van een webshop-account; afmelden kan via de "
            "voorkeuren-link onderaan elke mail."
        ),
    )
    email_pref_token = models.UUIDField(default=uuid4, unique=True)

    mollie_customer_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "Klant-id bij Mollie (bv. cst_8wmqcHMN4U), nodig om een betaling aan een "
            "machtiging te koppelen bij automatische incasso. Een referentie, geen "
            "sleutel: hoort dus niet in een EncryptedCharField."
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["email"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(language_preference__in=["", "nl", "en", "de", "fr"]),
                name="customer_language_preference_supported",
            ),
            # Een interne systeemklant hoort bij precies een punt, en andersom.
            models.CheckConstraint(
                condition=(
                    models.Q(system_kind="counter", eigen_verkooppunt__isnull=True)
                    | models.Q(
                        system_kind="intern", is_system=True, eigen_verkooppunt__isnull=False
                    )
                ),
                name="customer_system_kind_matches_punt",
            ),
            models.UniqueConstraint(
                fields=["tenant", "eigen_verkooppunt"],
                condition=models.Q(system_kind="intern"),
                name="unique_systeemklant_per_eigen_verkooppunt",
            ),
            models.UniqueConstraint(
                Lower("email"),
                models.F("tenant"),
                name="unique_customer_email_per_tenant",
                condition=models.Q(email__gt=""),
            ),
        ]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Snapshot voor token-rotatie bij e-mailwijziging (zie save()).
        # get_deferred_fields() voorkomt een query als email niet geladen is.
        self._original_email: str | None = (
            None if "email" in self.get_deferred_fields() else self.email
        )

    def clean(self) -> None:
        """Een eigen verkooppunt hoort bij dezelfde bakkerij als de klant."""
        super().clean()
        if (
            self.eigen_verkooppunt_id is not None
            and self.eigen_verkooppunt is not None
            and self.eigen_verkooppunt.tenant_id != self.tenant_id
        ):
            raise ValidationError({"eigen_verkooppunt": "Verkooppunt van een andere bakkerij."})

    def save(self, *args: object, **kwargs: object) -> None:
        if not self.price_category_id:
            from products.models import PriceCategory

            self.price_category = PriceCategory.objects.for_tenant(self.tenant).get(slug="retail")

        # Token roteert alleen als het e-mailadres echt mee-opgeslagen wordt en wijzigt:
        # borging dat al verzonden mails niet bij de voorkeuren van een nieuw adres kunnen.
        update_fields = kwargs.get("update_fields")
        email_persisted = not (
            isinstance(update_fields, Collection) and "email" not in update_fields
        )
        if (
            self.pk
            and email_persisted
            and self._original_email is not None
            and self.email != self._original_email
        ):
            self.email_pref_token = uuid4()
            if isinstance(update_fields, Collection):
                kwargs["update_fields"] = {*update_fields, "email_pref_token"}

        super().save(*args, **kwargs)  # type: ignore[arg-type]
        self._original_email = self.email

    def __str__(self) -> str:
        return self.name

    @property
    def display_name(self) -> str:
        """Bedrijfsnaam als gevuld, anders contactpersoon."""
        return self.company_name or self.name

    @property
    def is_business(self) -> bool:
        """Klant is zakelijk als company_name gevuld of price_category niet retail."""
        if self.company_name:
            return True
        return self.price_category.slug != "retail"

    @property
    def effective_price_category_slug(self) -> str:
        """Slug voor prijslookup."""
        return self.price_category.slug


class Address(models.Model):
    """
    Simple customer address model for billing/shipping addresses.
    """

    KIND_BILLING = "billing"
    KIND_SHIPPING = "shipping"
    KIND_CHOICES = [
        (KIND_BILLING, "Billing"),
        (KIND_SHIPPING, "Shipping"),
    ]

    customer = models.ForeignKey(
        Customer,
        related_name="addresses",
        on_delete=models.CASCADE,
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    company = models.CharField(max_length=255, blank=True)
    first_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    address_1 = models.CharField(max_length=255, blank=True)
    address_2 = models.CharField(max_length=255, blank=True)
    postcode = models.CharField(max_length=32, blank=True)
    city = models.CharField(max_length=255, blank=True)
    country = models.CharField(max_length=2, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["customer", "kind", "id"]
        unique_together = ("customer", "kind")

    def __str__(self) -> str:
        return f"{self.customer.name} - {self.kind} address"


class NewsletterConsent(models.Model):
    """Actuele nieuwsbriefkeuze; geen account of bestelling vereist."""

    class Status(models.TextChoices):
        PENDING = "pending", "Nog niet bevestigd"
        CONFIRMED = "confirmed", "Bevestigd"
        UNSUBSCRIBED = "unsubscribed", "Afgemeld"

    objects: models.Manager[NewsletterConsent] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    email = models.EmailField(max_length=255)
    customer = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    source = models.CharField(max_length=64, blank=True)
    text_version = models.CharField(max_length=64, blank=True)
    requested_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    # Optioneel, alleen voor de aanhef ("Hoi Hanneke,"); early access vult het.
    voornaam = models.CharField(max_length=60, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower(Trim("email")), models.F("tenant"), name="newsletter_tenant_mailbox"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status="pending", confirmed_at__isnull=True, unsubscribed_at__isnull=True
                    )
                    | models.Q(
                        status="confirmed",
                        confirmed_at__isnull=False,
                        unsubscribed_at__isnull=True,
                        source__gt="",
                        text_version__gt="",
                    )
                    | models.Q(status="unsubscribed", unsubscribed_at__isnull=False)
                ),
                name="newsletter_consent_state",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.customer_id
            and not Customer.objects.filter(tenant_id=self.tenant_id, pk=self.customer_id).exists()
        ):
            raise ValidationError({"customer": "De klant hoort niet bij deze bakkerij."})
        if not self._state.adding:
            original = (
                # tenant-unscoped: oorspronkelijke identiteit controleren, geen uitleesroute.
                NewsletterConsent.objects.filter(pk=self.pk)
                .values("tenant_id", "email")
                .first()
            )
            if original != {"tenant_id": self.tenant_id, "email": self.email}:
                raise ValidationError("De mailbox en bakkerij van toestemming staan vast.")

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = self.email.strip().lower()
        self.full_clean()
        super().save(*args, **kwargs)


class NewsletterConsentEvent(models.Model):
    """Losse historische keuze, door de consentservice in dezelfde transactie toegevoegd."""

    objects: models.Manager[NewsletterConsentEvent] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    consent = models.ForeignKey(NewsletterConsent, on_delete=models.PROTECT, related_name="events")
    status = models.CharField(max_length=12, choices=NewsletterConsent.Status.choices)
    source = models.CharField(max_length=64)
    text_version = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self) -> None:
        super().clean()
        if (
            self.consent_id
            and not NewsletterConsent.objects.filter(
                tenant_id=self.tenant_id, pk=self.consent_id
            ).exists()
        ):
            raise ValidationError({"consent": "De toestemming hoort niet bij deze bakkerij."})

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise ValidationError("Toestemmingshistorie kan niet worden overschreven.")
        self.full_clean()
        super().save(*args, **kwargs)


from customers.models_verkooppunt import Verkooppunt  # noqa: E402,F401
