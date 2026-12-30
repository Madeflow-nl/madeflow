"""Per-tenant maintenance/write lock state + maintenance run audit trail."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.db import models

from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from .tenant import Tenant


class MaintenanceState(models.Model):
    """
    Per-tenant maintenance/write lock state.

    One instance per tenant. Used to control write access
    during maintenance operations (purge + sync).
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="maintenance_state",
    )
    write_locked = models.BooleanField(
        default=False, help_text="If True, all writes are blocked except maintenance actions"
    )
    locked_reason = models.TextField(
        blank=True, help_text='Reason why writes are locked (e.g., "Full purge in progress")'
    )
    locked_at = models.DateTimeField(
        null=True, blank=True, help_text="When write lock was activated"
    )
    locked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="maintenance_locks",
        help_text="User who activated the write lock",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "core"
        verbose_name = "Maintenance State"
        verbose_name_plural = "Maintenance State"
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        status = "LOCKED" if self.write_locked else "UNLOCKED"
        return f"Maintenance State: {status}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        super().save(*args, **kwargs)

    @classmethod
    def get_state(cls, tenant: Tenant) -> MaintenanceState:
        """Get the maintenance state instance for the given tenant."""
        obj, _created = cls.objects.get_or_create(
            tenant=tenant,
            defaults={"write_locked": False},
        )
        return obj


class MaintenanceRun(models.Model):
    """
    Logs each maintenance operation (purge, sync) for audit trail.
    """

    ACTION_CHOICES = [
        ("PURGE_DRY_RUN", "Purge (Dry Run)"),
        ("PURGE_EXEC", "Purge (Execute)"),
    ]

    action_type = models.CharField(
        max_length=20, choices=ACTION_CHOICES, help_text="Type of maintenance action"
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="maintenance_runs",
        help_text="User who initiated the action",
    )
    started_at = models.DateTimeField(
        auto_now_add=True, db_index=True, help_text="When the action started"
    )
    completed_at = models.DateTimeField(
        null=True, blank=True, help_text="When the action completed"
    )
    success = models.BooleanField(
        default=False, help_text="Whether the action completed successfully"
    )
    error_message = models.TextField(blank=True, help_text="Error message if action failed")
    params = models.JSONField(
        default=dict, blank=True, help_text="Parameters passed to the action (JSON)"
    )
    results = models.JSONField(default=dict, blank=True, help_text="Results of the action (JSON)")

    class Meta:
        app_label = "core"
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["started_at"]),
            models.Index(fields=["action_type", "started_at"]),
        ]

    def __str__(self) -> str:
        status = "SUCCESS" if self.success else "FAILED"
        return f"{self.get_action_type_display()} - {status} ({self.started_at})"


class MaintenanceTools(models.Model):
    """
    Dummy model: bestaat alleen zodat Django admin een sidebar/app-list entry maakt.
    Heeft geen database tabel.
    """

    class Meta:
        managed = False
        app_label = "core"
        verbose_name = "Maintenance / Data Tools"
        verbose_name_plural = "🔧 Maintenance / Data Tools"
