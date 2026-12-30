"""DailyCapacityOverride — per-dag afwijking van product.daily_capacity."""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class DailyCapacityOverride(models.Model):
    """Per-dag afwijking van de standaard daily_capacity van een product."""

    objects: models.Manager[DailyCapacityOverride] = TenantQuerySet.as_manager()

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="capacity_overrides",
    )
    date = models.DateField(db_index=True)
    capacity = models.PositiveIntegerField()
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="capacity_overrides",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        unique_together = [("product", "date")]

    def __str__(self) -> str:
        return f"{self.product.name} – {self.date} ({self.capacity})"
