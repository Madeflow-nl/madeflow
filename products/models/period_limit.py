"""PeriodCapacityLimit — eenmalige aantal-limiet voor een datum-bereik."""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class PeriodCapacityLimit(models.Model):
    """Aantal-plafond voor een product over een eenmalig datum-bereik.

    Stapelt als extra laag op daily_capacity en weekly_capacity; de strengste
    laag (laagste resterende aantal) bepaalt wat de klant nog kan bestellen.
    """

    objects: models.Manager[PeriodCapacityLimit] = TenantQuerySet.as_manager()

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="period_limits",
    )
    start_date = models.DateField()
    end_date = models.DateField()
    capacity = models.PositiveIntegerField()
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="period_limits",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        indexes = [models.Index(fields=["tenant", "start_date", "end_date"])]
        constraints = [
            # Fail-closed vangnet (ADR-0002 regel 2): geldt op elk schrijfpad
            # (serializer, shell, bulk, raw), niet alleen de buitendeur.
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="periodcapacitylimit_end_after_start",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.product.name} – {self.start_date}..{self.end_date} ({self.capacity})"
