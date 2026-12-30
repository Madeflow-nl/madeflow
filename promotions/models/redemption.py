"""Eén verzilvering: order, gratis regel of bevroren korting, en e-mailadres; één keer per adres per code.

Aan de kassa mag het e-mailadres leeg zijn; dan geldt alleen het maximum van de code.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower, Trim

from core.managers import TenantQuerySet


class PromoRedemption(models.Model):
    objects: models.Manager[PromoRedemption] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    promo = models.ForeignKey(
        "promotions.PromoCode", on_delete=models.PROTECT, related_name="redemptions"
    )
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="promo_redemption"
    )
    # De gratis regel bij een cadeaucode; leeg bij een korting (die zit in de productregels).
    order_line = models.OneToOneField(
        "orders.OrderLine",
        on_delete=models.PROTECT,
        related_name="promo_redemption",
        null=True,
        blank=True,
    )
    # Bevroren bij het plaatsen: de korting incl. btw (0 bij een cadeau), en bij sats ook het
    # aantal sats en de BTC/EUR-koers waarmee omgerekend is.
    discount_incl = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    discount_sats = models.PositiveIntegerField(null=True, blank=True)
    btc_eur_rate = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    # Leeg alleen aan de kassa-balie (besluit 2 PLAN_KASSA_ACTIECODES): dan telt alleen het maximum.
    email = models.EmailField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Gezet als de order geannuleerd wordt: de code is dan weer vrij voor dit adres,
    # de rij blijft als historie (en houdt de PROTECT-binding met de orderregel).
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower(Trim("email")),
                models.F("promo"),
                condition=models.Q(released_at__isnull=True) & ~models.Q(email=""),
                name="promo_redemption_promo_email_active",
            ),
            models.CheckConstraint(
                condition=models.Q(discount_incl__gte=0), name="promo_redemption_discount_gte_0"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        for field in ("promo", "order"):
            if getattr(self, f"{field}_id"):
                try:
                    related = getattr(self, field)
                except ObjectDoesNotExist:
                    errors[field] = "Deze verwijzing bestaat niet."
                    continue
                if related.tenant_id != self.tenant_id:
                    errors[field] = "Deze verwijzing hoort bij een andere bakkerij."
        if self.order_line_id:
            try:
                line = self.order_line
                line_order_id = line.order_id if line is not None else None
            except ObjectDoesNotExist:
                line_order_id = None
            if line_order_id is None or line_order_id != self.order_id:
                errors["order_line"] = "De cadeauregel hoort bij een andere bestelling."
        if errors:
            raise ValidationError(errors)

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = self.email.strip().lower()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.promo_id} - {self.email}"
