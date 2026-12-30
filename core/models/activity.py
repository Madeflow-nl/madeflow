"""Activity audit log + WhatsApp support-click tracking."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class ActivityLog(models.Model):
    """Generiek audit log voor acties die geen eigen specifieke log hebben.

    Vult de gaten naast OrderStatusLog, ProductChangeLog en IngredientChangeLog.
    Bewaartermijn 12 maanden: het maandelijkse ``cleanup_old_activity_logs``-command
    snoeit oudere entries (besluit 2026-06-12). De financiele AuditLog blijft
    onbeperkt; dit is een operationele audit-trail, geen boekhouding.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="activity_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="activity_logs",
    )
    action = models.CharField(
        max_length=50,
        help_text="Actie-type, bijv. 'settings_updated', 'customer_edited', 'invoice_paid'.",
    )
    target_type = models.CharField(
        max_length=50,
        help_text="Model-type van het doel, bijv. 'tenant', 'customer', 'invoice'.",
    )
    target_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="PK van het doel-object.",
    )
    target_label = models.CharField(
        max_length=200,
        blank=True,
        help_text="Leesbare naam van het doel, bijv. 'Jan de Vries'.",
    )
    changes = models.JSONField(
        default=dict,
        blank=True,
        help_text='Delta: {"veld": {"old": "x", "new": "y"}}.',
    )
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "-created_at"]),
            models.Index(fields=["target_type", "target_id"]),
            models.Index(fields=["actor", "-created_at"]),
        ]

    def __str__(self) -> str:
        actor_name = self.actor.username if self.actor else "systeem"
        return f"{actor_name}: {self.action} {self.target_type} {self.target_label}"


class SupportClick(models.Model):
    """Logs each click on the WhatsApp support button for analytics."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="support_clicks",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="support_clicks",
    )
    page_path = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["created_at"]),
            models.Index(fields=["tenant", "created_at"]),
        ]

    def __str__(self) -> str:
        ts = self.created_at.strftime("%Y-%m-%d %H:%M") if self.created_at else "–"
        return f"{self.user} – {self.page_path} ({ts})"
