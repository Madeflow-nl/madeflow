"""Handmatige korting aan de kassa: soort, waarde, toegepast bedrag en wie hem gaf.

Het bedrag zelf zit, net als een actiekorting, bevroren in ``OrderLine.promo_discount`` van de
productregels; daardoor rekenen dagomzet, factuur, retour en rapporten vanzelf mee. Dit record
is de herkomst ervan (docs/features/actiecodes.md, sectie "Kassa").
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class ManualDiscount(models.Model):
    KIND_EUR = "eur"
    KIND_PCT = "pct"
    KIND_CHOICES = [(KIND_EUR, "Bedrag"), (KIND_PCT, "Procent")]

    objects: models.Manager[ManualDiscount] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="manual_discount"
    )
    kind = models.CharField(max_length=3, choices=KIND_CHOICES)
    # Wat de kassamedewerker intikte: euro's incl. btw of een percentage.
    value = models.DecimalField(max_digits=10, decimal_places=2)
    # Wat er bij het geven echt af ging (afgetopt op het productbedrag), incl. btw.
    amount_incl = models.DecimalField(max_digits=10, decimal_places=2)
    given_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=["eur", "pct"]), name="manual_discount_kind_valid"
            ),
            models.CheckConstraint(
                condition=models.Q(value__gt=Decimal("0")), name="manual_discount_value_gt_0"
            ),
            models.CheckConstraint(
                condition=~models.Q(kind="pct") | models.Q(value__lte=Decimal("100")),
                name="manual_discount_pct_lte_100",
            ),
            models.CheckConstraint(
                condition=models.Q(amount_incl__gte=Decimal("0")),
                name="manual_discount_amount_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"Korting {self.value}{'%' if self.kind == self.KIND_PCT else ' EUR'} op {self.order_id}"
