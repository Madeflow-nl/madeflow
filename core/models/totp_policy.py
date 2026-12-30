"""TenantStaffTotpPolicy: per-(tenant, rol) of tweestapsverificatie verplicht is.

De tenant-brede hoofdschakelaar leeft op ``Tenant.totp_active``. Dit model legt
daaronder per rol vast of 2FA verplicht is. Alleen ``baker`` en ``employee``
worden als rij gebruikt: ``owner`` wordt in code afgedwongen zolang de master aan
staat (geen aparte rij), ``cashier`` is n.v.t. (PIN op gedeelde kassa-host).
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.models.tenant_staff import TenantStaff


class TenantStaffTotpPolicy(models.Model):
    """Of tweestapsverificatie verplicht is voor een rol binnen een tenant."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="totp_policies",
    )
    role = models.CharField(max_length=20, choices=TenantStaff.ROLE_CHOICES)
    required = models.BooleanField(default=True)

    class Meta:
        app_label = "core"
        ordering = ["tenant", "role"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "role"],
                name="unique_totp_policy_per_role",
            ),
        ]

    def __str__(self) -> str:
        state = "verplicht" if self.required else "optioneel"
        return f"{self.get_role_display()} @ {self.tenant.name}: 2FA {state}"
