"""Tests voor incl-snapshot write-pad in order_create + property fallback.

COMMIT_07: write-kant doet snapshot tijdens create_order/add_order_line.
Property unit_price_incl_vat leest kolom met fallback voor historische orders.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.services.order_create import create_order
from orders.services.order_edit import OrderEditService
from products.models import PriceCategory, Product, ProductOption, ProductPrice


class OrderCreateSnapshotB2CTests(MadeFlowTestCase):
    """B2C (display_incl_vat=True): drie incl-snapshots gevuld op OrderLine."""

    def setUp(self) -> None:
        super().setUp()
        # MadeFlowTestCase geeft retail-categorie display_incl_vat=True.
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="B2C Brood",
            vat_category=self.vat_laag,
            custom_text_fee=Decimal("0.50"),
            allows_custom_text=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("1.834862"),
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Snap Klant",
            price_category=self.price_category,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        from orders.models import PickupLocation
        from orders.services.order_create import OrderLineInput

        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="afhaal",
            type="pickup",
            is_active=True,
        )
        line_input = OrderLineInput(product_id=self.product.id, quantity=1, **kwargs)
        order, _ = create_order(
            customer=self.customer,
            lines=[line_input],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=self.price_category.slug,
            pickup_date=date.today() + timedelta(days=7),
            pickup_location=location,
        )
        return order

    def test_b2c_create_order_fills_unit_price_incl(self) -> None:
        """B2C order_create vult unit_price_incl met incl-stukprijs."""
        order = self._create_order()
        line = order.lines.first()
        assert line is not None
        self.assertIsNotNone(line.unit_price_incl)
        # 1.83 excl * 1.09 = 1.9947 -> 2.00 incl (ROUND_HALF_UP)
        self.assertEqual(line.unit_price_incl, Decimal("2.00"))

    def test_b2c_create_order_fills_custom_text_fee_incl_when_text_set(self) -> None:
        """custom_text_fee_incl gevuld als klant tekst koos."""
        order = self._create_order(custom_text="Gefeliciteerd")
        line = order.lines.first()
        assert line is not None
        self.assertIsNotNone(line.custom_text_fee_incl)
        # 0.50 excl * 1.09 = 0.545 -> 0.55 incl (ROUND_HALF_UP)
        self.assertEqual(line.custom_text_fee_incl, Decimal("0.55"))

    def test_b2c_create_order_no_custom_text_fee_when_empty(self) -> None:
        """custom_text_fee_incl is 0.00 als geen tekst gekozen."""
        order = self._create_order()
        line = order.lines.first()
        assert line is not None
        # Zonder custom_text wordt fee 0, snapshot is 0 (niet NULL).
        self.assertEqual(line.custom_text_fee_incl, Decimal("0.00"))

    def test_b2c_create_order_option_has_price_incl_key(self) -> None:
        """selected_options snapshot heeft price_incl-key voor B2C."""
        option = ProductOption.objects.create(
            product=self.product,
            name="Gesneden",
            price_adjustment=Decimal("0.50"),
        )
        order = self._create_order(selected_option_ids=[option.id])
        line = order.lines.first()
        assert line is not None
        self.assertTrue(len(line.selected_options) > 0)
        self.assertIn("price_incl", line.selected_options[0])
        # 0.50 excl * 1.09 = 0.545 -> 0.55 incl
        self.assertEqual(line.selected_options[0]["price_incl"], "0.55")


class OrderCreateSnapshotB2BTests(MadeFlowTestCase):
    """B2B (display_incl_vat=False): snapshot NULL, property valt terug."""

    def setUp(self) -> None:
        super().setUp()
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
            display_incl_vat=False,
            is_active=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="B2B Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("1.834862")
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Zakelijke Klant",
            price_category=self.wholesale,
        )

    def test_b2b_create_order_keeps_incl_snapshots_null(self) -> None:
        """B2B: snapshot velden blijven NULL, geen incl-context."""
        from orders.models import PickupLocation
        from orders.services.order_create import OrderLineInput

        location = PickupLocation.objects.create(
            tenant=self.tenant, name="afhaal", type="pickup", is_active=True
        )
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=self.wholesale.slug,
            pickup_date=date.today() + timedelta(days=7),
            pickup_location=location,
        )
        line = order.lines.first()
        assert line is not None
        self.assertIsNone(line.unit_price_incl)


class OrderLinePropertyFallbackTests(MadeFlowTestCase):
    """Property unit_price_incl_vat: kolom met fallback."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Prop Brood", vat_category=self.vat_laag
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Prop Klant", price_category=self.price_category
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date="2026-05-16",
            total=Decimal("2.00"),
        )

    def test_property_reads_column_when_snapshot_present(self) -> None:
        """Snapshot ingevuld -> property returnt kolom-waarde, niet de fallback."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),
            total_price=Decimal("1.834862"),
            tax_rate=Decimal("0.0900"),
        )
        self.assertEqual(line.unit_price_incl_vat, Decimal("2.00"))

    def test_property_falls_back_when_snapshot_null(self) -> None:
        """Snapshot NULL -> property valt terug op forward-formule."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=None,
            total_price=Decimal("1.834862"),
            tax_rate=Decimal("0.0900"),
        )
        # 1.834862 * 1.09 = 1.99999958 -> 2.00 (ROUND_HALF_UP)
        self.assertEqual(line.unit_price_incl_vat, Decimal("2.00"))

    def test_custom_text_fee_incl_vat_property_uses_column(self) -> None:
        """custom_text_fee_incl_vat leest kolom als die er is."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            total_price=Decimal("1.834862"),
            tax_rate=Decimal("0.0900"),
            custom_text_fee=Decimal("0.50"),
            custom_text_fee_incl=Decimal("0.55"),
        )
        self.assertEqual(line.custom_text_fee_incl_vat, Decimal("0.55"))

    def test_custom_text_fee_incl_vat_falls_back_when_null(self) -> None:
        """custom_text_fee_incl_vat fallback voor historische regels."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            total_price=Decimal("1.834862"),
            tax_rate=Decimal("0.0900"),
            custom_text_fee=Decimal("0.50"),
            custom_text_fee_incl=None,
        )
        # 0.50 * 1.09 = 0.545 -> 0.55
        self.assertEqual(line.custom_text_fee_incl_vat, Decimal("0.55"))


class OrderEditAddLineSnapshotTests(MadeFlowTestCase):
    """OrderEditService.add_order_line vult unit_price_incl voor B2C."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Edit Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("1.834862")
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Edit Klant", price_category=self.price_category
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date="2026-05-16",
            total=Decimal("0.00"),
            status="paid",
        )

    def test_add_order_line_b2c_fills_snapshot(self) -> None:
        """add_order_line voor B2C-categorie vult unit_price_incl."""
        service = OrderEditService()
        service.add_order_line(order=self.order, product_id=self.product.id, quantity=1)
        line = self.order.lines.first()
        assert line is not None
        self.assertIsNotNone(line.unit_price_incl)
        self.assertEqual(line.unit_price_incl, Decimal("2.00"))
