"""ProductOption: een keuze in een keuzelijst (ADR-0025), bijv. 'gesneden', 'Pistache', '2 personen'."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.validators import RegexValidator
from django.db import models


class ProductOption(models.Model):
    """Product option (e.g. 'sliced', 'gift wrapped'). Not a separate product."""

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="options",
        null=True,
        blank=True,
        help_text="Alleen bij de eigen lijst Opties van een product; een gedeelde keuze heeft er geen.",
    )
    lijst = models.ForeignKey(
        "products.Keuzelijst",
        on_delete=models.CASCADE,
        related_name="keuzes",
        help_text="De keuzelijst waar deze keuze in staat (ADR-0025).",
    )
    name = models.CharField(max_length=100)
    price_adjustment = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        default=Decimal("0.00"),
        help_text="Prijsaanpassing excl BTW. 6 decimalen voor BTW round-trip precisie, zie ADR-0006.",
    )
    getal = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Optioneel getal voor het rapport, bijv. 2 bij '2 personen'.",
    )
    kleur = models.CharField(
        max_length=7,
        blank=True,
        default="",
        validators=[RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Een kleur is #RRGGBB of leeg.")],
        help_text="Optionele kleur voor de stip in de kassa, bijv. #93C47D voor pistache.",
    )
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = "products"
        ordering = ["display_order", "name"]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Een optie zonder lijst komt in de lijst Opties van zijn product (ADR-0025 Regel 6)."""
        from .keuzelijst import koppel_aan_optielijst, verruim_optielijst

        nieuw_in_lijst = self.lijst_id is None
        if nieuw_in_lijst:
            koppel_aan_optielijst(self)
        super().save(*args, **kwargs)
        if nieuw_in_lijst:
            verruim_optielijst(self)

    def __str__(self) -> str:
        adj = f" (+€{self.price_adjustment})" if self.price_adjustment else ""
        return f"{self.name}{adj}"

    @property
    def price_adjustment_incl(self) -> Decimal:
        """Prijsaanpassing inclusief BTW, berekend op basis van product.vat_category."""
        if self.product is not None and self.product.vat_category is not None:
            rate = self.product.vat_category.rate
        else:
            rate = Decimal("0")
        return (self.price_adjustment * (1 + rate)).quantize(Decimal("0.01"))


class ProductOptionPrice(models.Model):
    """Meerprijs van een ProductOption voor één specifieke prijscategorie.

    Spiegelt ``ProductPrice``: koppelt een optie aan een prijscategorie met een
    eigen meerprijs (excl BTW) en een beschikbaar-toggle. Ontbreekt er een rij
    voor een categorie, dan valt de prijs terug op ``ProductOption.price_adjustment``
    (B1-terugval). De resolve-logica leeft in ``pricing/services.py`` (COMMIT_2).

    Tenant-scoping loopt via ``option -> product -> tenant`` en ``category -> tenant``;
    er is geen directe tenant-FK, net als bij ``ProductPrice``.
    """

    option = models.ForeignKey(
        ProductOption,
        on_delete=models.CASCADE,
        related_name="category_prices",
    )
    category = models.ForeignKey(
        "products.PriceCategory",
        on_delete=models.CASCADE,
        related_name="option_prices",
    )
    price_adjustment = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        default=Decimal("0"),
        help_text="Meerprijs excl BTW voor deze categorie. 6 decimalen voor BTW round-trip precisie, zie ADR-0006.",
    )
    is_available = models.BooleanField(
        default=True,
        help_text="Optie zichtbaar en bestelbaar voor deze klantgroep.",
    )

    class Meta:
        app_label = "products"
        unique_together = [("option", "category")]
        ordering = ["option", "category"]

    def __str__(self) -> str:
        return f"{self.option.name} — {self.category.name}: +€{self.price_adjustment}"
