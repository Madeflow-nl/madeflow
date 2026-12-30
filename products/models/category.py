"""ProductCategory — categorisatie voor POS/order-creation filtering."""

from __future__ import annotations

from typing import Any

from django.db import models
from django.utils.text import slugify

from core.managers import TenantQuerySet


class ProductCategory(models.Model):
    """
    Product category for categorization.

    Categories can be used to filter products in the POS/order creation view.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="product_categories",
    )
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100)
    is_active = models.BooleanField(default=True)
    show_in_pos = models.BooleanField(default=False)
    show_in_webshop = models.BooleanField(default=True)
    hide_products_from_webshop = models.BooleanField(
        default=False,
        help_text="Verberg alle producten van deze categorie uit de webshop (wel aan de kassa).",
    )
    hide_products_from_ophaalpunt = models.BooleanField(
        default=False,
        help_text=(
            "Verberg alle producten van deze categorie op het zelfbedienings-ophaalpunt "
            "(wel in de webshop en aan de kassa)."
        ),
    )
    display_order = models.PositiveIntegerField(default=0)
    ledger_category = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Grootboekrekening code voor boekhouding export (bijv. 8400)",
    )
    # Enkelvoudige cadeaubon (docs/features/kassa-cadeaubon.md): een bon die maar voor één
    # btw-tarief geldt (een ijsbon op 9%). Btw bij verkoop, bij inwisselen niet opnieuw omzet.
    single_purpose_voucher = models.BooleanField(default=False, db_default=False)
    zoektekst = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Eén zin van de bakker over dit schap. Staat in het zoekresultaat van Google "
            "onder de winkelpagina van de categorie."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "products"
        ordering = ["display_order", "name"]
        unique_together = [("tenant", "slug")]
        verbose_name = "Product Category"
        verbose_name_plural = "Product Categories"

    def __str__(self) -> str:
        return self.name

    def save(self, *args: Any, **kwargs: Any) -> None:
        if getattr(self, "_vertaalde_weergave", False):
            raise ValueError("Categorie met vertaalde weergave wordt nooit opgeslagen.")
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)
