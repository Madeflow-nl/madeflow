"""Eén mutatie op een cadeaubon: het grootboek van de bon, alleen toevoegen."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from core.managers import TenantQuerySet


class GiftVoucherMutation(models.Model):
    class Kind(models.TextChoices):
        SALE = "sale", "Verkocht"
        IMPORT = "import", "Overgenomen"
        REDEEM = "redeem", "Ingewisseld"
        RESTORE = "restore", "Teruggezet"
        VOID = "void", "Vervallen"

    #: Soorten die het saldo verlagen; de rest verhoogt het.
    DEBITS = frozenset({Kind.REDEEM, Kind.VOID})

    objects: models.Manager[GiftVoucherMutation] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    voucher = models.ForeignKey(
        "vouchers.GiftVoucher", on_delete=models.PROTECT, related_name="mutations"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    # Altijd positief; de soort bepaalt de richting.
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    order = models.ForeignKey(
        "orders.Order",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="gift_voucher_mutations",
    )
    payment = models.ForeignKey(
        "payments.Payment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="gift_voucher_mutations",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["tenant", "order"], name="gift_voucher_mut_order")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="gift_voucher_mutation_amount_gt_0"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        for field in ("voucher", "order"):
            if getattr(self, f"{field}_id"):
                try:
                    related = getattr(self, field)
                except ObjectDoesNotExist:
                    errors[field] = "Deze verwijzing bestaat niet."
                    continue
                if related.tenant_id != self.tenant_id:
                    errors[field] = "Deze verwijzing hoort bij een andere bakkerij."
        if errors:
            raise ValidationError(errors)

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)
