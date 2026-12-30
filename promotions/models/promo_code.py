"""Een gedeelde actiecode: vanaf een minimumbedrag een vast product cadeau of een korting.

Soorten (docs/features/actiecodes.md, Korting): cadeau (``product``), vast bedrag (``eur``),
percentage van de producten (``pct``) of een vast aantal sats bij betalen met bitcoin (``sats``).
Elke soort draagt precies zijn eigen veld; model en database bewaken dat allebei.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.managers import TenantQuerySet
from promotions.codes import PROMO_CODE_PATTERN, normalize_promo_code

# Bovengrens voor het aantal cadeaustuks per code: een traktatie, geen bestelling.
MAX_REWARD_QUANTITY = 12

if TYPE_CHECKING:
    from products.models import Product


def reward_product_problem(product: Any, tenant_id: int) -> str:
    """Waarom dit product geen cadeau kan zijn; leeg = in orde.

    Zelfde regels als ``create_order``: een hoofdproduct dat alleen via varianten te
    bestellen is weigert de order, en een boeking gaat nooit samen met iets anders.
    """
    from products.services.bestelbaar import weiger_hoofdproduct_met_varianten

    if product.tenant_id != tenant_id:
        return _("Het cadeauproduct hoort bij een andere bakkerij.")
    if product.boeking_effectief:
        return _("Een boeking kan geen cadeau van een actiecode zijn.")
    try:
        weiger_hoofdproduct_met_varianten(product.tenant, [product.pk])
    except ValueError:
        return _("Kies een variant als cadeau, niet het hoofdproduct.")
    return ""


_NO_AMOUNTS = (
    models.Q(discount_amount__isnull=True)
    & models.Q(discount_percentage__isnull=True)
    & models.Q(discount_sats__isnull=True)
)
_NO_PCT_SATS = models.Q(discount_percentage__isnull=True) & models.Q(discount_sats__isnull=True)
_NO_AMOUNT_SATS = models.Q(discount_amount__isnull=True) & models.Q(discount_sats__isnull=True)
_NO_AMOUNT_PCT = models.Q(discount_amount__isnull=True) & models.Q(discount_percentage__isnull=True)
_NO_REWARD = models.Q(reward_product__isnull=True)

# Per soort het veld dat gevuld moet zijn (de rest blijft leeg).
_KIND_FIELD = {
    "product": "reward_product",
    "eur": "discount_amount",
    "pct": "discount_percentage",
    "sats": "discount_sats",
}


class PromoCode(models.Model):
    KIND_PRODUCT = "product"
    KIND_EUR = "eur"
    KIND_PCT = "pct"
    KIND_SATS = "sats"
    KIND_CHOICES = [
        (KIND_PRODUCT, gettext_lazy("Gratis product")),
        (KIND_EUR, gettext_lazy("Korting in euro")),
        (KIND_PCT, gettext_lazy("Korting in procent")),
        (KIND_SATS, gettext_lazy("Korting in sats (bij betalen met bitcoin)")),
    ]

    objects: models.Manager[PromoCode] = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    code = models.CharField(max_length=32)
    kind = models.CharField(max_length=8, choices=KIND_CHOICES, default=KIND_PRODUCT)
    # Alleen bij soort ``product``; leeg bij een korting.
    reward_product = models.ForeignKey(
        "products.Product", on_delete=models.PROTECT, null=True, blank=True
    )
    # Hoeveel stuks van het cadeauproduct (docs/features/actiecodes.md, Aantal); 1 bij een korting.
    reward_quantity = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(MAX_REWARD_QUANTITY)]
    )
    # Incl. btw, over de productregels (nooit over verzending).
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Alleen geldig bij betalen met bitcoin; bij plaatsen omgerekend met de BTCPay-koers.
    discount_sats = models.PositiveIntegerField(null=True, blank=True)
    min_amount_incl = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))]
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    is_active = models.BooleanField(default=False)
    # Leeg = onbeperkt; telt verzilveringen zonder released_at (docs/features/actiecodes.md, Deeplink).
    max_uses = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    # Uit = het cadeau alleen bij afhalen; aan = ook per post (de klant betaalt de verzending).
    allows_post = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-starts_at", "code"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "code"], name="promo_code_tenant_code"),
            models.CheckConstraint(
                condition=models.Q(min_amount_incl__gte=0), name="promo_code_min_amount_gte_0"
            ),
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")),
                name="promo_code_ordered_window",
            ),
            models.CheckConstraint(
                condition=models.Q(reward_quantity__gte=1)
                & models.Q(reward_quantity__lte=MAX_REWARD_QUANTITY),
                name="promo_code_reward_quantity_range",
            ),
            models.CheckConstraint(
                condition=models.Q(max_uses__isnull=True) | models.Q(max_uses__gte=1),
                name="promo_code_max_uses_gte_1",
            ),
            # Leeg (NULL) telt in een CHECK als "goed"; daarom staat isnull=False er expliciet bij.
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(kind="product")
                        & models.Q(reward_product__isnull=False)
                        & _NO_AMOUNTS
                    )
                    | (
                        models.Q(kind="eur", discount_amount__isnull=False, discount_amount__gt=0)
                        & _NO_PCT_SATS
                        & _NO_REWARD
                    )
                    | (
                        models.Q(kind="pct", discount_percentage__isnull=False)
                        & models.Q(discount_percentage__gt=0)
                        & models.Q(discount_percentage__lte=100)
                        & _NO_AMOUNT_SATS
                        & _NO_REWARD
                    )
                    | (
                        models.Q(kind="sats", discount_sats__isnull=False, discount_sats__gt=0)
                        & _NO_AMOUNT_PCT
                        & _NO_REWARD
                    )
                ),
                name="promo_code_kind_fields",
            ),
        ]

    def gift_product(self) -> Product:
        """Het cadeauproduct; alleen bij soort ``product`` (fail-closed bij een korting)."""
        if self.reward_product is None:
            raise ValueError("Deze actiecode geeft korting, geen cadeauproduct.")
        return self.reward_product

    @property
    def is_discount(self) -> bool:
        """Korting (euro, procent of sats) in plaats van een gratis product."""
        return self.kind != self.KIND_PRODUCT

    def clean_fields(self, exclude: Any = None) -> None:
        # Normaliseren vóór de veldcheck, zodat " graan broeders 5 " niet op lengte strandt.
        self.code = normalize_promo_code(self.code)
        super().clean_fields(exclude=exclude)

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        if not PROMO_CODE_PATTERN.match(self.code):
            errors["code"] = _("Een code bestaat uit 3 tot 32 letters en cijfers.")
        if self.reward_product_id and self.tenant_id:
            problem = reward_product_problem(self.reward_product, self.tenant_id)
            if problem:
                errors["reward_product"] = problem
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors["ends_at"] = _("De einddatum moet na de startdatum liggen.")
        errors.update(self._kind_problems())
        if errors:
            raise ValidationError(errors)

    def _kind_problems(self) -> dict[str, str]:
        """Per soort: het eigen veld gevuld en geldig, de velden van andere soorten leeg."""
        own = _KIND_FIELD.get(self.kind)
        if own is None:
            return {}  # onbekende soort: de choices-check van clean_fields meldt hem al
        errors: dict[str, str] = {}
        for field in _KIND_FIELD.values():
            value = getattr(self, f"{field}_id" if field == "reward_product" else field)
            if field != own and value is not None:
                errors[field] = _("Dit veld hoort niet bij deze soort actiecode.")
        if self.kind != self.KIND_PRODUCT and self.reward_quantity != 1:
            errors["reward_quantity"] = _("Dit veld hoort niet bij deze soort actiecode.")
        if self.kind == self.KIND_PRODUCT and self.reward_product_id is None:
            errors["reward_product"] = _("Kies het product dat de klant cadeau krijgt.")
        elif self.kind == self.KIND_EUR and not (self.discount_amount and self.discount_amount > 0):
            errors["discount_amount"] = _("Vul een kortingsbedrag hoger dan € 0 in.")
        elif self.kind == self.KIND_PCT and not (
            self.discount_percentage and Decimal("0") < self.discount_percentage <= Decimal("100")
        ):
            errors["discount_percentage"] = _(
                "Vul een percentage van meer dan 0 en hooguit 100 in."
            )
        elif self.kind == self.KIND_SATS and not (self.discount_sats and self.discount_sats > 0):
            errors["discount_sats"] = _("Vul een aantal sats hoger dan 0 in.")
        return errors

    def save(self, *args: Any, **kwargs: Any) -> None:
        # Ook gewone ORM-writes normaliseren en controleren de productbinding.
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.code
