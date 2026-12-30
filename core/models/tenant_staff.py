"""TenantStaff: koppelt User aan Tenant met een specifieke rol."""

from __future__ import annotations

from typing import Any, ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models, transaction

from core.language_policy import LANGUAGE_CHOICES
from core.managers import TenantQuerySet


class TenantStaff(models.Model):
    """Koppelt een User aan een Tenant met een specifieke rol.

    Rolhierarchie (elke rol is een subset van de rol erboven):
        superuser (Django is_superuser, geen TenantStaff nodig)
        > owner (40) - alles binnen tenant
        > baker (30) - producten, recepturen, productie, orders, klanten, kassa
        > employee (20) - orders, klanten, kassa
        > cashier (10) - kassa, orderlijst en kassatelling
    """

    objects = TenantQuerySet.as_manager()

    ROLE_CASHIER = "cashier"
    ROLE_EMPLOYEE = "employee"
    ROLE_BAKER = "baker"
    ROLE_OWNER = "owner"

    ROLE_CHOICES = [
        (ROLE_CASHIER, "Kassa"),
        (ROLE_EMPLOYEE, "Medewerker"),
        (ROLE_BAKER, "Productie"),
        (ROLE_OWNER, "Eigenaar"),
    ]

    ROLE_LEVELS: ClassVar[dict[str, int]] = {
        ROLE_CASHIER: 10,
        ROLE_EMPLOYEE: 20,
        ROLE_BAKER: 30,
        ROLE_OWNER: 40,
    }

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tenant_staff",
    )
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="staff",
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    is_active = models.BooleanField(default=True)
    session_generation = models.UUIDField(default=uuid4, editable=False)
    language_preference = models.CharField(
        max_length=2, choices=LANGUAGE_CHOICES, blank=True, default="", editable=False
    )

    # Uitnodiging
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invited_staff",
    )
    invited_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)

    # Kassa-voorbereiding (toekomstig)
    pin_hash = models.CharField(
        max_length=128,
        blank=True,
        help_text="Gehashte PIN voor kassa-login (toekomstig).",
    )
    login_type = models.CharField(
        max_length=10,
        choices=[("password", "Wachtwoord"), ("pin", "Pincode")],
        default="password",
    )
    # Rechten in de kassa voor een kassamedewerker (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, de productowner
    # 30 nov): standaard uit. Medewerker, bakker en eigenaar mogen het altijd.
    mag_derving = models.BooleanField(
        default=False, help_text="Kassa: derving invoeren bij dagafsluiten."
    )
    mag_kastelling = models.BooleanField(
        default=False, help_text="Kassa: de la tellen (kassatelling)."
    )
    mag_dagrapport = models.BooleanField(
        default=False, help_text="Kassa: het dagrapport bekijken (Orders › Dagrapport)."
    )
    failed_pin_attempts = models.PositiveSmallIntegerField(
        default=0,
        help_text="Opeenvolgende foute pincode-pogingen; eigen teller, los van axes.",
    )
    pin_locked_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Pincode-login geblokkeerd tot dit moment na te veel foute pogingen.",
    )

    # Activiteit tracking
    last_active_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Laatste activiteit, bijgewerkt max eens per uur.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "core"
        ordering = ["tenant", "role", "user__username"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(language_preference__in=["", "nl", "en", "de", "fr"]),
                name="staff_language_preference_supported",
            ),
            models.UniqueConstraint(
                fields=["user", "tenant"],
                name="unique_staff_per_tenant",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user.username} @ {self.tenant.name} ({self.get_role_display()})"

    @transaction.atomic
    def save(self, *args: Any, **kwargs: Any) -> None:
        fields = kwargs.get("update_fields")
        if self.pk and (fields is None or fields):
            # tenant-unscoped: eigen rij vergrendelen, nooit een tenantlookup voor toegang.
            old = (
                TenantStaff.objects.select_for_update(of=("self",))
                .order_by()
                .filter(pk=self.pk)
                .first()
            )
            if old is not None:
                revoke = (fields is None or "is_active" in fields) and not self.is_active
                revoke |= (fields is None or "role" in fields) and old.role != self.role
                for field in ("user", "tenant"):
                    revoke |= (fields is None or field in fields) and (
                        getattr(old, f"{field}_id") != getattr(self, f"{field}_id")
                    )
                self.session_generation = uuid4() if revoke else old.session_generation
                if fields is not None and revoke:
                    kwargs["update_fields"] = {*fields, "session_generation"}
            else:
                self.session_generation = uuid4()
        super().save(*args, **kwargs)

    def has_role(self, minimum_role: str) -> bool:
        """Check of deze staff member minstens het gegeven rolniveau heeft."""
        return self.ROLE_LEVELS.get(self.role, 0) >= self.ROLE_LEVELS.get(minimum_role, 0)

    @property
    def role_level(self) -> int:
        """Numeriek rolniveau voor vergelijkingen."""
        return self.ROLE_LEVELS.get(self.role, 0)
