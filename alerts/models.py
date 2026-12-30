from __future__ import annotations

from django.db import models
from django.db.models import Q

from core.managers import TenantQuerySet


class Alert(models.Model):
    """Internal notification for a tenant (recipe changes, stock, reviews, etc.)."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="alerts",
    )
    alert_type = models.CharField(max_length=50)
    title = models.CharField(max_length=200)
    message = models.TextField()
    link = models.CharField(max_length=500, blank=True, default="")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    related_object_type = models.CharField(max_length=50, blank=True, default="")
    related_object_id = models.PositiveIntegerField(null=True, blank=True)
    # Renderbaar per werktaal (COMMIT_86): een geregistreerde gebeurteniscode met beperkte
    # parameters (`alerts/language.py`). Leeg = oude melding; title/message zijn dan de
    # expliciete NL-historie en worden nooit achteraf vertaald.
    event_code = models.CharField(max_length=64, blank=True, default="")
    event_params = models.JSONField(blank=True, default=dict)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["tenant", "is_read"],
                name="alert_tenant_read_idx",
            ),
            models.Index(
                fields=["is_read"],
                name="alert_unread_idx",
                condition=Q(is_read=False),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.alert_type})"
