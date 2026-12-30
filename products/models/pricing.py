"""Pricing-modellen: PriceCategory (klantgroep), VatCategory (BTW), ProductPrice."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils.text import slugify
from django.utils.translation import gettext_noop

from core.constants import MAX_ORDER_CUTOFF_DAYS
from core.managers import TenantQuerySet
from pricing.utils import quantize_for_display


class PriceCategory(models.Model):
    """
    Price category for product pricing tiers.

    Used to define different price levels (e.g., Retail, Wholesale)
    that can be assigned to products.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="price_categories",
    )
    name = models.CharField(max_length=100)
    slug = models.SlugField()
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)
    display_incl_vat = models.BooleanField(
        default=True,
        help_text="True = toon prijzen inclusief BTW (retail). False = toon exclusief BTW (wholesale).",
    )
    source_category = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="derived_categories",
        help_text="Broncategorie voor afgeleide prijsberekening. Leeg = eigen prijzen.",
    )
    discount_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Kortingspercentage t.o.v. broncategorie (bijv. 15.00 voor 15% korting).",
    )
    free_shipping_threshold = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Gratis verzending vanaf",
        help_text="Gratis verzending boven dit bedrag. Leeg = tenant standaard.",
    )
    minimum_order_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Minimaal bestelbedrag",
        help_text="Minimaal bestelbedrag. Leeg = tenant standaard.",
    )
    fulfilment_mode = models.CharField(
        max_length=30,
        choices=[
            ("pickup_only", "Alleen afhalen"),
            ("delivery_only", "Alleen bezorgen"),
            ("pickup_and_delivery", "Afhalen en bezorgen"),
        ],
        blank=True,
        default="",
        verbose_name="Bezorgmodus",
        help_text="Bezorgmodus voor deze prijscategorie. Leeg = tenant instelling.",
    )
    bezorgdag_kiezen = models.BooleanField(
        null=True,
        blank=True,
        default=None,
        verbose_name="Dag kiezen bij bezorgen",
        help_text="Kiest de klant zelf een bezorgdag? Leeg = tenant instelling.",
    )
    cutoff_time = models.TimeField(
        null=True,
        blank=True,
        verbose_name="Besteltijd (cutoff)",
        help_text="Cutoff-tijd voor deze prijscategorie. Leeg = tenant standaard.",
    )
    order_cutoff_days = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(MAX_ORDER_CUTOFF_DAYS)],
        verbose_name="Besteltijd (dagen vooraf)",
        help_text="Minimaal aantal dagen vooraf voor deze prijscategorie. Leeg = tenant standaard.",
    )

    PAYMENT_METHOD_CHOICES_WEB = [
        ("mollie", gettext_noop("Online betalen")),
        ("cod", gettext_noop("Afrekenen bij afhalen")),
        ("on_account", gettext_noop("Op rekening")),
        # Alleen zichtbaar/instelbaar met de feature gate Tenant.bitcoin_enabled
        # (PLAN_BITCOIN_BETAALMETHODE); de checkout gate't verder op config+health.
        ("bitcoin", gettext_noop("Bitcoin")),
    ]

    allowed_payment_methods = models.JSONField(
        default=list,
        blank=True,
        verbose_name="Toegestane betaalwijzes",
        help_text='Betaalwijzes voor deze prijscategorie. Bijv. ["mollie", "cod", "on_account"].',
    )
    is_default = models.BooleanField(
        default=False,
        verbose_name="Standaardcategorie",
        help_text="Standaardcategorie kan niet verwijderd worden.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "products"
        ordering = ["display_order", "name"]
        unique_together = [("tenant", "slug")]
        verbose_name = "Prijscategorie"
        verbose_name_plural = "Prijscategorieen"
        constraints = [
            models.CheckConstraint(
                check=~models.Q(source_category=models.F("id")),
                name="pricecategory_no_self_reference",
            ),
            models.CheckConstraint(
                check=(
                    models.Q(source_category__isnull=True, discount_percentage__isnull=True)
                    | models.Q(source_category__isnull=False, discount_percentage__isnull=False)
                ),
                name="pricecategory_derived_pair",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """Validate derived pricing constraints."""
        super().clean()
        has_source = self.source_category_id is not None
        has_discount = self.discount_percentage is not None
        if has_source != has_discount:
            raise ValidationError(
                "Broncategorie en kortingspercentage moeten beide ingevuld of beide leeg zijn."
            )
        if has_source:
            if self.source_category_id == self.pk:
                raise ValidationError("Broncategorie mag niet naar zichzelf verwijzen.")
            if self.source_category and self.source_category.tenant_id != self.tenant_id:
                raise ValidationError("Broncategorie moet bij dezelfde bakkerij horen.")
            if self.source_category and self.source_category.source_category_id is not None:
                raise ValidationError(
                    "Broncategorie mag niet zelf een afgeleide categorie zijn (max 1 niveau)."
                )

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class VatCategory(models.Model):
    """
    VAT category for tax rates.

    Used to define different VAT rates (e.g., Laag 9%, Hoog 21%)
    that can be assigned to products. Centralizing VAT rates means
    a rate change affects all future usage automatically.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="vat_categories",
    )
    name = models.CharField(max_length=100)
    slug = models.SlugField()
    objects = TenantQuerySet.as_manager()
    rate = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        help_text="BTW-tarief als decimaal (bijv. 0.09 voor 9%)",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        ordering = ["name"]
        unique_together = [("tenant", "slug")]
        verbose_name = "VAT Category"
        verbose_name_plural = "VAT Categories"

    def __str__(self) -> str:
        return f"{self.name} ({self.rate * 100:.0f}%)"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)


class ProductPrice(models.Model):
    """
    Price for a product in a specific price category.

    Links products to price categories with a specific price value.
    """

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="prices",
    )
    category = models.ForeignKey(
        PriceCategory,
        on_delete=models.PROTECT,
        related_name="product_prices",
    )
    price = models.DecimalField(
        max_digits=14,
        decimal_places=6,
        help_text="Prijs excl BTW. 6 decimalen voor BTW round-trip precisie, zie ADR-0006.",
    )
    is_available = models.BooleanField(
        default=True,
        help_text="Product zichtbaar en bestelbaar voor deze klantgroep.",
    )
    is_manually_set = models.BooleanField(
        default=False,
        help_text="True als de bakker de prijs handmatig heeft aangepast (niet auto-berekend).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        unique_together = [("product", "category")]
        ordering = ["product", "category"]

    def __str__(self) -> str:
        return f"{self.product.name} — {self.category.name}: €{quantize_for_display(self.price)}"
