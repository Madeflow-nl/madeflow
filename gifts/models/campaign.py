"""Configuratie voor één tenantgebonden campagne met een vast cadeauproduct."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from core.managers import TenantQuerySet


class GiftCampaign(models.Model):
    objects: models.Manager[GiftCampaign] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    slug = models.SlugField(max_length=80)
    name = models.CharField(max_length=160)
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT)
    is_active = models.BooleanField(default=False)
    issuance_limit = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    validity_days = models.PositiveSmallIntegerField(default=90, editable=False)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    # Bevestigmail (templates/emails/gift_signup_confirm.*): leeg = het blok valt weg.
    persoonlijke_alinea = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Persoonlijke alinea onder 'Van mij, voor jou' in de bevestigmail, "
            "bijvoorbeeld wie de berichten schrijft. Leeg = geen persoonlijk blok."
        ),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "slug"], name="gift_campaign_tenant_slug"),
            models.CheckConstraint(
                condition=models.Q(issuance_limit__gt=0), name="gift_campaign_positive_limit"
            ),
            models.CheckConstraint(
                condition=models.Q(validity_days=90), name="gift_campaign_ninety_days"
            ),
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")),
                name="gift_campaign_ordered_window",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.product_id and self.tenant_id and self.product.tenant_id != self.tenant_id:
            raise ValidationError({"product": "Het cadeauproduct hoort bij een andere bakkerij."})

    def save(self, *args: Any, **kwargs: Any) -> None:
        # Ook gewone ORM-writes controleren de productbinding. Bulk/update is geen
        # configuratie-ingang; uitgifteservices controleren de tenant opnieuw.
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name
