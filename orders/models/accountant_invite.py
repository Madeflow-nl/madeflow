"""Uitnodiging voor de boekhouder in de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W9).

De eigenaar stuurt zijn boekhouder een link naar alleen de gekozen stappen. Hier staat alleen de
hash van de link, nooit de link zelf. Een uitnodiging werkt 14 dagen en één keer, en de eigenaar
kan hem intrekken. Alleen ``orders/services/setup_wizard/invite.py`` schrijft.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class AccountantInvite(models.Model):
    """Een link voor de boekhouder; ``used_at`` of ``revoked_at`` gevuld = dood."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="accountant_invites"
    )
    email = models.EmailField()
    steps = models.JSONField(default=list, help_text="Stapsoorten die de boekhouder invult.")
    may_connect = models.BooleanField(
        default=False,
        help_text=(
            "De boekhouder mag Exact Online koppelen (V6). Starten blijft van de eigenaar, en "
            "een bestaande koppeling vervangen kan hij niet."
        ),
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "token_hash"], name="accountant_invite_lookup")]

    def __str__(self) -> str:
        return f"Uitnodiging boekhouder ({self.created_at:%d-%m-%Y})"
