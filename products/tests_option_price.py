"""Tests voor het ProductOptionPrice-model (COMMIT_1).

Dekt de DB-constraints en defaults van het per-categorie optieprijs-model.
Resolve-logica (B1-terugval, is_available=False) zit in COMMIT_2 en wordt daar getest.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase
from products.models import (
    Product,
    ProductOption,
    ProductOptionPrice,
)


class ProductOptionPriceModelTests(MadeFlowTestCase):
    """Constraints en defaults van ProductOptionPrice."""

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
            price_adjustment=Decimal("0.40"),
        )

    def test_happy_path_construction(self) -> None:
        """Een per-categorie optieprijs voor een eigen-tenant categorie kan aangemaakt worden."""
        record = ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
            price_adjustment=Decimal("0.50"),
        )
        self.assertEqual(record.option, self.option)
        self.assertEqual(record.category, self.price_category)
        self.assertEqual(record.price_adjustment, Decimal("0.50"))
        # Reverse-relatie via related_name werkt.
        self.assertIn(record, self.option.category_prices.all())
        self.assertIn(record, self.price_category.option_prices.all())

    def test_is_available_defaults_to_true(self) -> None:
        """Zonder expliciete waarde is een optie beschikbaar voor de categorie."""
        record = ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
        )
        self.assertIs(record.is_available, True)
        # price_adjustment default is 0 (excl BTW).
        self.assertEqual(record.price_adjustment, Decimal("0"))

    def test_unique_together_option_category(self) -> None:
        """Een tweede rij met dezelfde (option, category) is een IntegrityError."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
            price_adjustment=Decimal("0.50"),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ProductOptionPrice.objects.create(
                    option=self.option,
                    category=self.price_category,
                    price_adjustment=Decimal("0.99"),
                )
        # Geen tweede rij blijven hangen.
        self.assertEqual(
            ProductOptionPrice.objects.filter(
                option=self.option, category=self.price_category
            ).count(),
            1,
        )
