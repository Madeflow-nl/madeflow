"""Het concept van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W6).

Wat de eigenaar of zijn boekhouder per stap kiest, staat hier tot de eigenaar bevestigt. Niets
hiervan raakt de koppeling; alleen ``orders/services/setup_wizard/draft.py`` ``confirm_draft``
schrijft via de stekker van het pakket. Eén concept per bakkerij.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class AccountingSetupDraft(models.Model):
    """De keuzes in de wizard die nog niet bevestigd zijn."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="accounting_setup_drafts"
    )
    package = models.CharField(max_length=30, help_text="Pakketnaam uit het inrichtingsregister.")
    answers = models.JSONField(default=dict, blank=True)
    route = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Wie vult het in: self (eigenaar) of accountant (boekhouder); leeg = eigenaar.",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant"], name="accounting_setup_draft_one_per_tenant")
        ]

    def __str__(self) -> str:
        return f"Concept boekhoudwizard ({self.package})"
