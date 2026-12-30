"""ProductCategoryOrder — per-categorie volgorde van producten in de webshop.

Losgekoppeld van ``Product.webshop_order`` (de "Alles"-volgorde). Elke rij legt
vast op welke positie een product binnen één categorie staat. Een product zonder
rij voor een categorie valt terug op ``webshop_order`` (lazy: de rij ontstaat bij
de eerste per-categorie sort van die combinatie).

Directe ``tenant``-FK voor defense-in-depth en snelle ``.for_tenant()``-queries.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class ProductCategoryOrder(models.Model):
    """Volgnummer van een product binnen één categorie (webshop-sortering)."""

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="product_category_orders",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="category_orders",
    )
    category = models.ForeignKey(
        "products.ProductCategory",
        on_delete=models.CASCADE,
        related_name="product_orders",
    )
    order = models.PositiveIntegerField(
        help_text="Volgorde binnen deze categorie (lager = eerder).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "products"
        ordering = ["category", "order"]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "category"],
                name="uniq_pco_product_category",
            ),
        ]
        indexes = [
            models.Index(fields=["category", "order"]),
        ]

    def __str__(self) -> str:
        return f"product={self.product_id} categorie={self.category_id} order={self.order}"
