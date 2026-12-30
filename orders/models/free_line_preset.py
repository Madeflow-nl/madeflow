"""FreeLinePreset: per-tenant preset voor een vrije verkoop ('Diversen 9%' e.d.).

Geeft een los bedrag een vast BTW-tarief (via VatCategory), een label en een
grootboekrekening, zonder een nep-product in de catalogus. De koppeling aan
order_create + de fail-closed ledger-mapping-check volgt in COMMIT_5; de
beheer-UI in COMMIT_11.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantScopedQuerySetMixin


class FreeLinePresetQuerySet(TenantScopedQuerySetMixin, models.QuerySet["FreeLinePreset"]):
    """Tenant-scoped queryset met een `active()`-helper bovenop `for_tenant()`."""

    def active(self) -> FreeLinePresetQuerySet:
        """Alleen actieve presets (voor de kassa-/order-knoppenrij)."""
        return self.filter(is_active=True)


class FreeLinePreset(models.Model):
    """Per-tenant vrije-verkoop preset: label + BTW-tarief + grootboekrekening."""

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="free_line_presets",
    )
    name = models.CharField(
        max_length=100,
        help_text="Label op de knop en op de bon, bv. 'Diversen 9%'.",
    )
    vat_category = models.ForeignKey(
        "products.VatCategory",
        on_delete=models.PROTECT,
        related_name="free_line_presets",
        help_text="Bron van het BTW-tarief; 1 bron, geen vrij client-tarief.",
    )
    ledger_category = models.CharField(
        max_length=50,
        help_text=(
            "Grootboek-code voor de boekhouding (bv. '8001'). Moet bestaan in de "
            "tenant-ledger-mapping; die check is fail-closed in de service (COMMIT_5), "
            "niet hier - de mapping kan nog ontbreken bij het aanmaken van een preset."
        ),
    )
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = FreeLinePresetQuerySet.as_manager()

    class Meta:
        app_label = "orders"
        ordering = ["sort_order", "name"]
        verbose_name = "Vrije-verkoop preset"
        verbose_name_plural = "Vrije-verkoop presets"

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        """Fail-closed: de VatCategory moet van dezelfde tenant zijn.

        Voorkomt dat een preset stilletjes een tarief van een andere bakkerij
        leent. De ledger-mapping-check zit bewust in de service (COMMIT_5).
        """
        super().clean()
        if (
            self.vat_category_id
            and self.tenant_id
            and self.vat_category.tenant_id != self.tenant_id
        ):
            raise ValidationError({"vat_category": "BTW-categorie hoort bij een andere tenant."})
