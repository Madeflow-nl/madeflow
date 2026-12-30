"""Wat er na de markt over is van een interne bestelling (eigen verkooppunt).

Per interne bestelling en product één regel met het aantal dat terugkwam. Het
voorstel voor volgende week trekt dit af van wat er besteld was. Los van de
postretour (``orders/models/retour.py``) en van ``kassa.Leftover``.
Zie docs/features/eigen-verkooppunten.md.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class InterneRetour(models.Model):
    """Aantal stuks van *product* dat over was van interne bestelling *order*.

    Nul is een echte waarde ("ingevuld, niets over"); geen regel betekent nog
    niet ingevuld. ``verkleint_voorstel`` uit: het telt als derving, maar het
    voorstel voor volgende week gaat er niet van af (productowner 17 dec 2026).
    """

    objects: models.Manager[InterneRetour] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    order = models.ForeignKey(
        "orders.Order", on_delete=models.CASCADE, related_name="interne_retouren"
    )
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT, related_name="+")
    aantal = models.PositiveIntegerField()
    # Uit = alleen derving: het voorstel voor volgende week blijft het hele aantal.
    verkleint_voorstel = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order", "product"], name="interne_retour_uniek_per_order_product"
            )
        ]

    def __str__(self) -> str:
        return f"Over: {self.aantal} van product {self.product_id} (order {self.order_id})"
