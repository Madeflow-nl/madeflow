"""Cadeaubon: vooraf betaald tegoed met een code en een saldo.

Geen korting en geen actiecode: inwisselen is een betaling (``Payment`` met methode
``cadeaubon``), de verkoop is tegoed in de boeking. Het saldo verandert alleen via de
services in ``vouchers/services``, altijd samen met een ``GiftVoucherMutation``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from core.managers import TenantQuerySet
from core.model_fields import EncryptedCharField


class GiftVoucher(models.Model):
    class Origin(models.TextChoices):
        SALE = "sale", "Verkocht"
        IMPORT = "import", "Overgenomen"

    objects: models.Manager[GiftVoucher] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    # De code is geld: versleuteld opgeslagen voor herdruk, opzoeken gaat via de digest.
    code = EncryptedCharField(max_length=255)
    code_digest = models.CharField(max_length=64)
    # Laatste vier tekens: het enige stuk van de code dat in lijsten en logs mag.
    code_tail = models.CharField(max_length=4)
    initial_amount = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    balance = models.DecimalField(max_digits=10, decimal_places=2)
    # Laatste dag waarop de bon geldt; leeg = geldig tot het saldo op is.
    valid_until = models.DateField(null=True, blank=True)
    blocked_at = models.DateTimeField(null=True, blank=True)
    origin = models.CharField(max_length=10, choices=Origin.choices, default=Origin.SALE)
    # Verkochte bon: de orderregel en het volgnummer binnen die regel (2 stuks = 1 en 2).
    order_line = models.ForeignKey(
        "orders.OrderLine",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="gift_vouchers",
    )
    sequence = models.PositiveSmallIntegerField(default=1)
    # Enkelvoudige bon: het btw-tarief waarvoor hij geldt (btw al bij verkoop betaald). Leeg =
    # gewone (meervoudige) bon: tegoed zonder btw, geldt voor alles.
    vat_rate = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "code_digest"], name="gift_voucher_tenant_code_digest"
            ),
            models.UniqueConstraint(
                fields=["order_line", "sequence"],
                condition=models.Q(order_line__isnull=False),
                name="gift_voucher_line_sequence",
            ),
            models.CheckConstraint(
                condition=models.Q(balance__gte=0), name="gift_voucher_balance_gte_0"
            ),
            models.CheckConstraint(
                condition=models.Q(balance__lte=models.F("initial_amount")),
                name="gift_voucher_balance_lte_initial",
            ),
            models.CheckConstraint(
                condition=models.Q(initial_amount__gt=0), name="gift_voucher_initial_gt_0"
            ),
        ]

    def __str__(self) -> str:
        return f"Cadeaubon ...{self.code_tail}"

    def clean(self) -> None:
        super().clean()
        if self.order_line_id:
            try:
                line_tenant_id = self.order_line.order.tenant_id if self.order_line else None
            except ObjectDoesNotExist:
                line_tenant_id = None
            if line_tenant_id != self.tenant_id:
                raise ValidationError(
                    {"order_line": "Deze orderregel hoort bij een andere bakkerij."}
                )

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def is_expired(self, now: datetime | None = None) -> bool:
        if self.valid_until is None:
            return False
        return timezone.localdate(now or timezone.now()) > self.valid_until

    def is_usable(self, now: datetime | None = None) -> bool:
        """Kan er nu mee betaald worden: saldo, niet geblokkeerd, niet verlopen."""
        return self.balance > 0 and self.blocked_at is None and not self.is_expired(now)
