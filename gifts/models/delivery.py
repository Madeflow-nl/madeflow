"""Duurzame deduplicatie blijft gelden nadat een tijdelijke Redis-sleutel vervalt."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet


class GiftDelivery(models.Model):
    objects: models.Manager[GiftDelivery] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    grant = models.ForeignKey("gifts.GiftGrant", on_delete=models.PROTECT)
    delivery_key = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "delivery_key"], name="gift_delivery_tenant_key"
            )
        ]

    def clean(self) -> None:
        super().clean()
        if self.grant_id and self.grant.tenant_id != self.tenant_id:
            raise ValidationError({"grant": "Dit cadeau hoort bij een andere bakkerij."})

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)
