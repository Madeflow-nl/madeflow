"""Een bestelling zonder omzet: de reden, wie het koos en wanneer.

Elke afgeronde bestelling hoort in een dagomzet, op een factuur, of heeft een
benoemde reden waarom er geen omzet is (vrijwilligersvergoeding, gift, ...). Dit
record is die reden. De redenen zelf beheert elke bakkerij; een vrije toelichting
vangt de uitzonderingen. Zie docs/features/afrekenkeuze-bij-afronden.md.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet

DEFAULT_REASONS = (
    "Vrijwilligersvergoeding",
    "Gift",
    "Eigen gebruik",
    "Oninbaar",
    "Dubbel ingevoerd",
)


class NoRevenueReason(models.Model):
    """Een reden die de bakkerij kan kiezen bij "Geen omzet"."""

    objects: models.Manager[NoRevenueReason] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "name"], name="no_revenue_reason_unique_name")
        ]

    def __str__(self) -> str:
        return self.name


class OrderNoRevenue(models.Model):
    """Vastgelegde keuze dat een bestelling geen omzet is."""

    objects: models.Manager[OrderNoRevenue] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="no_revenue"
    )
    reason = models.ForeignKey(
        NoRevenueReason, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # De naam van de reden op het moment van kiezen: blijft leesbaar als de bakkerij
    # de reden later hernoemt of weghaalt.
    reason_label = models.CharField(max_length=80, blank=True)
    note = models.CharField(max_length=255, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(reason_label="") | ~models.Q(note=""),
                name="order_no_revenue_reason_or_note",
            )
        ]

    def __str__(self) -> str:
        return f"Geen omzet ({self.reason_label or self.note}) op {self.order_id}"
