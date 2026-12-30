"""DashboardVisit, IntegrityCheckResult, and IntegrityCheckRun models."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from core.models import Tenant  # noqa: F401


class DashboardVisit(models.Model):
    """Track when a user last visited the dashboard.

    OneToOneField on user: each user has at most one record.
    ``visited_at`` stores the *previous* visit timestamp (read first, then
    overwritten with now()).
    """

    objects = TenantQuerySet.as_manager()

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="dashboard_visit",
    )
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
    )
    visited_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["user"]),
        ]

    def __str__(self) -> str:
        return f"DashboardVisit user={self.user_id} at {self.visited_at}"


class IntegrityCheckResult(models.Model):
    """Resultaat van een integriteitscheck per tenant+check_id. Wordt overschreven bij elke run."""

    objects = TenantQuerySet.as_manager()

    STATUS_CHOICES = [
        ("ok", "OK"),
        ("fail", "Fout"),
        ("warn", "Waarschuwing"),
        ("info", "Informatie"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="integrity_checks",
    )
    check_id = models.CharField(max_length=50)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    label = models.CharField(max_length=100)
    message = models.TextField()
    detail_count = models.IntegerField(default=0)
    details_json = models.JSONField(default=list, blank=True)
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("tenant", "check_id")
        ordering = ["tenant", "check_id"]

    def __str__(self) -> str:
        return f"{self.tenant} - {self.check_id}: {self.status}"


class IntegrityCheckRun(models.Model):
    """Logt elke integriteitscheck-run met alle resultaten als snapshot."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="integrity_runs",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    ok_count = models.IntegerField(default=0)
    warn_count = models.IntegerField(default=0)
    fail_count = models.IntegerField(default=0)
    info_count = models.IntegerField(default=0)
    score = models.IntegerField(default=0)
    results_json = models.JSONField(default=list)

    class Meta:
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["tenant", "-started_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.tenant} - {self.started_at:%Y-%m-%d %H:%M} - score {self.score}%"
