"""Generieke AuditLog: één tabel voor mutatie-historie over meerdere domeinen.

Wordt geschreven door per-domein-helpers (`orders/services/audit.py`,
`recurring_orders/services/audit.py` straks) - niet rechtstreeks aanroepen.

Tenant-scoping verplicht via een eigen `tenant` FK (geen join via
`target.tenant`). Lezen via `AuditLog.objects.for_tenant(tenant)`. Geen
IP/user-agent vastlegging (privacy-besluit, zie PLAN_ORDER_WIJZIGING beslissing 10).
"""

from __future__ import annotations

from typing import Any

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from core.managers import TenantQuerySet


class ActorType(models.TextChoices):
    """Bron van een audit-actie."""

    CUSTOMER = "customer", "Klant"
    STAFF = "staff", "Medewerker"
    SYSTEM = "system", "Systeem"
    API = "api", "API"


class AuditLog(models.Model):
    """Generieke mutatie-log: koppelt een actie aan een willekeurig target-model.

    `target` is een GenericForeignKey naar bv. `orders.Order`, straks ook
    `recurring_orders.ScheduleTemplate`. `field_changes` JSONField bevat de
    domein-specifieke delta (bv. `{"pickup_date": {"old": "...", "new": "..."}}`).
    """

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)

    target_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    target_id = models.PositiveIntegerField()
    target = GenericForeignKey("target_content_type", "target_id")

    actor_user = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_actions",
    )
    actor_type = models.CharField(max_length=16, choices=ActorType.choices)

    action = models.CharField(
        max_length=64,
        help_text="Domein-specifieke actie-naam (bv. 'line_added', 'pickup_date_changed').",
    )
    field_changes = models.JSONField(
        default=dict,
        blank=True,
        help_text="Delta-info: {'field': {'old': x, 'new': y}} of vrij JSON-blok.",
    )

    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "core"
        ordering = ["-timestamp"]
        indexes = [
            models.Index(
                fields=["tenant", "target_content_type", "target_id", "-timestamp"],
                name="auditlog_tenant_target_idx",
            ),
        ]

    def __str__(self) -> str:
        ct = self.target_content_type.model
        return (
            f"{self.timestamp:%Y-%m-%d %H:%M} {self.actor_type}/{self.action} {ct}#{self.target_id}"
        )

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Vangnet: full_clean voor save zodat actor_type-choices afgedwongen wordt."""
        if "update_fields" not in kwargs:
            self.full_clean(exclude=["target", "timestamp"])
        super().save(*args, **kwargs)
