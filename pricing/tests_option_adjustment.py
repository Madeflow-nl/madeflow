"""Tests voor resolve_option_adjustment() — de enige waarheid voor optieprijzen.

Dekt de drie gedragingen (per-categorie hit, B1-terugval, A2-onbeschikbaar) plus
tenant-isolatie. Call-sites (order_create/webshop/pos/picker) komen in COMMIT_3+.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from pricing.services import resolve_option_adjustment
from products.models import Product, ProductOption, ProductOptionPrice


class ResolveOptionAdjustmentTests(MadeFlowTestCase):
    """Per-categorie hit, B1-terugval en A2-onbeschikbaarheid binnen één tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            vat_category=self.vat_laag,
        )
        self.option = ProductOption.objects.create(
            product=self.product,
            name="Gesneden",
            price_adjustment=Decimal("0.25"),
        )

    def test_per_category_hit_returns_row_price(self) -> None:
        """Een beschikbare per-categorie rij wint van het flat-bedrag."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
            price_adjustment=Decimal("0.40"),
            is_available=True,
        )
        self.assertEqual(
            resolve_option_adjustment(self.option, self.price_category),
            Decimal("0.40"),
        )

    def test_no_row_falls_back_to_flat_adjustment(self) -> None:
        """Geen rij voor deze categorie -> B1-terugval op option.price_adjustment, beschikbaar."""
        self.assertEqual(
            resolve_option_adjustment(self.option, self.price_category),
            Decimal("0.25"),
        )

    def test_unavailable_row_returns_none(self) -> None:
        """Rij met is_available=False -> optie geldt niet voor deze categorie (None)."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
            price_adjustment=Decimal("0.40"),
            is_available=False,
        )
        self.assertIsNone(resolve_option_adjustment(self.option, self.price_category))


class ResolveOptionAdjustmentTenantIsolationTests(TwoTenantTestCase):
    """Een categorie van een andere tenant lekt geen rij; valt terug op B1."""

    def test_other_tenant_category_falls_back_to_flat(self) -> None:
        """Helper met een vreemde-tenant categorie vindt geen rij -> B1-terugval, geen lek."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            vat_category=self.vat_laag,
        )
        option = ProductOption.objects.create(
            product=product,
            name="Gesneden",
            price_adjustment=Decimal("0.25"),
        )
        # Een per-categorie rij bestaat voor de EIGEN categorie...
        ProductOptionPrice.objects.create(
            option=option,
            category=self.price_category,
            price_adjustment=Decimal("0.40"),
            is_available=True,
        )
        # ...maar resolven tegen de categorie van de andere tenant vindt niets
        # en valt terug op het flat-bedrag van de option zelf.
        self.assertEqual(
            resolve_option_adjustment(option, self.other_price_category),
            Decimal("0.25"),
        )
