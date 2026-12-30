"""Audit-logs voor product-wijzigingen + klant-ratings."""

from __future__ import annotations

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class ProductChangeLog(models.Model):
    """Audit trail for product changes."""

    ACTION_CHOICES = [
        ("created", "Aangemaakt"),
        ("updated", "Bijgewerkt"),
        ("archived", "Gearchiveerd"),
        ("restored", "Hersteld"),
        ("duplicated", "Gedupliceerd"),
        ("price_changed", "Prijs gewijzigd"),
    ]

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="changelog",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=50, choices=ACTION_CHOICES)
    changes = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "products"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.product.name} - {self.action} - {self.created_at}"


class ProductRating(models.Model):
    """Sterren-rating van een klant voor een product in een specifieke bestelling."""

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    stars = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="Beoordeling van 1 tot 5 sterren.",
    )
    feedback = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "products"
        unique_together = [("product", "order")]
        verbose_name = "Productbeoordeling"
        verbose_name_plural = "Productbeoordelingen"

    def __str__(self) -> str:
        return f"{self.product} - {self.stars}★ ({self.order.order_number})"
