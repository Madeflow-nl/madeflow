"""Tests voor 0046_pricing_padding_to_6dec data-migratie.

Geen MIGRATE_FROM-framework (te complex voor de waarde). In plaats daarvan:
roept de migratie-functie direct aan op echte apps en verifieert dat
ProductPrice.price, ProductOption.price_adjustment, en Product.custom_text_fee
6-decimal exponent hebben na uitvoering, plus idempotentie bij herhaalde run.
"""

from __future__ import annotations

import importlib
from decimal import Decimal

from django.apps import apps

from core.test_base import MadeFlowTestCase
from products.models import Product, ProductOption, ProductPrice

_migration = importlib.import_module("products.migrations.0046_pricing_padding_to_6dec")
pad_prices_to_6dec = _migration.pad_prices_to_6dec


class PricingPaddingMigrationTests(MadeFlowTestCase):
    """Idempotente padding-functie verifieert 6-decimal storage canon."""

    def setUp(self) -> None:
        super().setUp()
        # Schrijf product met prijs, optie en custom_text_fee (post-0045 schema).
        self.product = Product.objects.create(
            name="Padding Test", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.pp = ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("3.50"),
        )
        self.opt = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self.product.custom_text_fee = Decimal("1.25")
        self.product.save(update_fields=["custom_text_fee"])

    def test_padding_function_results_in_6_decimal_exponent(self) -> None:
        """Na pad_prices_to_6dec staat alles op exponent -6."""
        pad_prices_to_6dec(apps, None)

        self.pp.refresh_from_db()
        self.opt.refresh_from_db()
        self.product.refresh_from_db()

        self.assertEqual(self.pp.price.as_tuple().exponent, -6)
        self.assertEqual(self.opt.price_adjustment.as_tuple().exponent, -6)
        assert self.product.custom_text_fee is not None
        self.assertEqual(self.product.custom_text_fee.as_tuple().exponent, -6)

    def test_padding_is_idempotent(self) -> None:
        """Herhaalde aanroep wijzigt niets en faalt niet."""
        pad_prices_to_6dec(apps, None)
        pp_after_first = ProductPrice.objects.get(pk=self.pp.pk).price
        pad_prices_to_6dec(apps, None)
        pp_after_second = ProductPrice.objects.get(pk=self.pp.pk).price
        self.assertEqual(pp_after_first, pp_after_second)

    def test_padding_preserves_value(self) -> None:
        """1,83 blijft 1,830000 (geen waarde-wijziging, alleen precisie)."""
        # Set a known value via raw SQL trick of via .update (om model auto-cast te vermijden)
        ProductPrice.objects.filter(pk=self.pp.pk).update(price=Decimal("1.83"))
        pad_prices_to_6dec(apps, None)
        self.pp.refresh_from_db()
        self.assertEqual(self.pp.price, Decimal("1.830000"))
        self.assertEqual(self.pp.price.as_tuple().exponent, -6)
