"""Demo leads (email + bron + tenant) — captured tijdens demo-gebruik."""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class DemoLead(models.Model):
    """Email lead captured during demo usage."""

    objects = TenantQuerySet.as_manager()

    email = models.EmailField()
    name = models.CharField(max_length=200, blank=True)
    source = models.CharField(
        max_length=50,
        help_text="Which action triggered the capture, e.g. 'checkout', 'order_status'.",
    )
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="demo_leads",
    )
    message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core"
        constraints = [
            models.UniqueConstraint(
                fields=["email", "source", "tenant"],
                name="unique_demo_lead_per_source",
            ),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.email} ({self.source})"


class DemoInvite(models.Model):
    """Een verstuurde demo-invite; ankerpunt voor de meter-events (groep B demo-brug).

    Bewust geen hergebruik van DemoLead: die heeft een unieke sleutel ``(email, source,
    tenant)`` met "één capture per bron-actie"-semantiek. De meter wil het omgekeerde -
    één proactief verstuurde invite met daaraan meerdere verschillende events.
    """

    class Versie(models.TextChoices):
        PROSPECT = "A", "A (per prospect)"
        WEBSITE = "B", "B (website-standaard)"

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="demo_invites",
    )
    recipient_email = models.EmailField()
    recipient_name = models.CharField(max_length=200, blank=True)
    versie = models.CharField(
        max_length=1,
        choices=Versie.choices,
        default=Versie.PROSPECT,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"DemoInvite {self.recipient_email} ({self.versie})"


class DemoInviteEvent(models.Model):
    """Eén meter-event aan een invite. Bewust geen PII: alleen type + tijdstip."""

    class Type(models.TextChoices):
        OPENED = "opened", "Mail geopend"
        CUSTOMER_JOURNEY = "customer_journey", "Klantreis doorlopen"
        BACKOFFICE = "backoffice", "Backoffice in"

    invite = models.ForeignKey(
        DemoInvite,
        on_delete=models.CASCADE,
        related_name="events",
    )
    type = models.CharField(max_length=20, choices=Type.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "core"
        constraints = [
            models.UniqueConstraint(
                fields=["invite", "type"],
                name="unique_demo_invite_event_per_type",
            ),
        ]
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.invite_id}:{self.type}"
