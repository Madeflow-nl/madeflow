"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductPrice,
    VatCategory,
)


class CheckoutWithOptionsTest(TestCase):
    """Test checkout with variants and options."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.retail_category = PriceCategory.objects.get(slug="retail")
        self.vat_category, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Laag",
            defaults={"slug": "laag", "rate": Decimal("0.09")},
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.pickup_location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.pickup_date = date.today() + timedelta(days=2)

        # Parent product
        self.parent = Product.objects.create(
            name="Zuurdesem",
            sku="ZD01",
            is_active=True,
            vat_category=self.vat_category,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.parent, category=self.retail_category, price=Decimal("5.00")
        )

        # Variant
        self.variant = Product.objects.create(
            name="Zuurdesem",
            sku="ZD01-H",
            variant_name="Heel",
            parent=self.parent,
            is_active=True,
            vat_category=self.vat_category,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.variant, category=self.retail_category, price=Decimal("7.00")
        )

        # Option on parent
        self.option = ProductOption.objects.create(
            product=self.parent,
            name="Gesneden",
            price_adjustment=Decimal("0.50"),
            is_active=True,
        )

    def test_checkout_with_variant(self) -> None:
        """Order with variant product uses variant price (excl BTW)."""
        lines = [OrderLineInput(product_id=self.variant.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.pickup_date,
            pickup_location=self.pickup_location,
            tenant=self.tenant,
        )
        line = order.lines.first()
        assert line is not None
        # Price 7.00 excl BTW -> unit_price = 7.00
        self.assertEqual(line.unit_price, Decimal("7.00"))

    def test_checkout_with_options(self) -> None:
        """Order with options adds price_adjustment to total."""
        lines = [
            OrderLineInput(
                product_id=self.variant.pk,
                quantity=2,
                selected_option_ids=[self.option.pk],
            )
        ]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.pickup_date,
            pickup_location=self.pickup_location,
            tenant=self.tenant,
        )
        line = order.lines.first()
        assert line is not None
        # Variant price 7.00 + option 0.50 = 7.50 excl BTW
        self.assertEqual(line.unit_price, Decimal("7.50"))

    def test_orderline_snapshots_options(self) -> None:
        """OrderLine.selected_options stores option snapshot."""
        lines = [
            OrderLineInput(
                product_id=self.variant.pk,
                quantity=1,
                selected_option_ids=[self.option.pk],
            )
        ]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.pickup_date,
            pickup_location=self.pickup_location,
            tenant=self.tenant,
        )
        line = order.lines.first()
        assert line is not None
        self.assertEqual(len(line.selected_options), 1)
        self.assertEqual(line.selected_options[0]["name"], "Gesneden")
        self.assertEqual(line.selected_options[0]["price"], "0.50")
        self.assertIn("id", line.selected_options[0])

    def test_option_price_server_validated(self) -> None:
        """Server recalculates option prices, ignores client values."""
        # Change option price to 1.00 on server
        self.option.price_adjustment = Decimal("1.00")
        self.option.save()

        # De variant, niet het hoofdproduct: dat is sinds 28 sep 2026 niet los te
        # bestellen zodra het varianten heeft.
        lines = [
            OrderLineInput(
                product_id=self.variant.pk,
                quantity=1,
                selected_option_ids=[self.option.pk],
            )
        ]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.pickup_date,
            pickup_location=self.pickup_location,
            tenant=self.tenant,
        )
        line = order.lines.first()
        assert line is not None
        # 7.00 (variant) + 1.00 = 8.00 excl BTW
        self.assertEqual(line.unit_price, Decimal("8.00"))

    def test_options_belong_to_parent(self) -> None:
        """Options on parent are resolved when ordering a variant."""
        lines = [
            OrderLineInput(
                product_id=self.variant.pk,
                quantity=1,
                selected_option_ids=[self.option.pk],
            )
        ]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.pickup_date,
            pickup_location=self.pickup_location,
            tenant=self.tenant,
        )
        line = order.lines.first()
        assert line is not None
        # Option belongs to parent, variant ordered -> should still resolve
        self.assertEqual(len(line.selected_options), 1)
        self.assertEqual(line.selected_options[0]["name"], "Gesneden")
