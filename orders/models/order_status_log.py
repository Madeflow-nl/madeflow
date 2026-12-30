"""OrderStatusLog: audit-log voor elke order-status-transitie."""

from __future__ import annotations

from django.db import models


class OrderStatusLog(models.Model):
    """Audit log for every order status transition."""

    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.CASCADE,
        related_name="status_logs",
    )
    old_status = models.CharField(max_length=50)
    new_status = models.CharField(max_length=50)
    actor = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    via = models.CharField(
        max_length=20,
        help_text="Source: backoffice, webhook, system",
    )
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "orders"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["order", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"Order {self.order_id}: {self.old_status} -> {self.new_status} ({self.via})"
