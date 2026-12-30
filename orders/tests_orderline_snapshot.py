"""Tests voor OrderLine drie incl-snapshotvelden + precisie-uitbreiding.

Schema-validatie en data-integriteit van COMMIT_06. Property-fallback en
service-write tests komen in COMMIT_07.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product


class OrderLineIncSnapshotSchemaTests(MadeFlowTestCase):
    """Schema-tests: drie incl-velden bestaan, precisie klopt, nullable werkt."""

    def test_unit_price_incl_field_exists_and_nullable(self) -> None:
        """OrderLine kan opgeslagen worden zonder unit_price_incl."""
        field = OrderLine._meta.get_field("unit_price_incl")
        self.assertTrue(field.null)
        self.assertEqual(field.decimal_places, 2)
        self.assertEqual(field.max_digits, 10)

    def test_custom_text_fee_incl_field_exists_and_nullable(self) -> None:
        """OrderLine kan opgeslagen worden zonder custom_text_fee_incl."""
        field = OrderLine._meta.get_field("custom_text_fee_incl")
        self.assertTrue(field.null)
        self.assertEqual(field.decimal_places, 2)

    def test_unit_price_precision_six_decimals(self) -> None:
        """OrderLine.unit_price storage canon is 6 decimalen."""
        field = OrderLine._meta.get_field("unit_price")
        self.assertEqual(field.decimal_places, 6)
        self.assertEqual(field.max_digits, 14)

    def test_total_price_blijft_2_decimal(self) -> None:
        """Display-rand: total_price blijft 2 decimalen (cf ADR-0006)."""
        field = OrderLine._meta.get_field("total_price")
        self.assertEqual(field.decimal_places, 2)


class OrderLineIncSnapshotStorageTests(MadeFlowTestCase):
    """Schrijf-tests: nieuwe regels kunnen incl-snapshot opslaan."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Snapshot Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Snap Klant",
            price_category=self.price_category,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date="2026-05-16",
            total=Decimal("2.00"),
        )

    def test_can_store_unit_price_incl_snapshot(self) -> None:
        """Nieuwe OrderLine kan unit_price_incl opslaan."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),
            total_price=Decimal("1.83"),
            tax_rate=Decimal("0.0900"),
        )
        line.refresh_from_db()
        self.assertEqual(line.unit_price, Decimal("1.834862"))
        self.assertEqual(line.unit_price_incl, Decimal("2.00"))

    def test_can_store_custom_text_fee_incl_snapshot(self) -> None:
        """Nieuwe OrderLine kan custom_text_fee_incl opslaan."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            total_price=Decimal("1.83"),
            tax_rate=Decimal("0.0900"),
            custom_text_fee=Decimal("0.50"),
            custom_text_fee_incl=Decimal("0.55"),
        )
        line.refresh_from_db()
        self.assertEqual(line.custom_text_fee_incl, Decimal("0.55"))

    def test_can_store_selected_options_with_price_incl(self) -> None:
        """selected_options JSON ondersteunt price_incl per item."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            total_price=Decimal("1.83"),
            tax_rate=Decimal("0.0900"),
            selected_options=[
                {"id": "1", "name": "Gesneden", "price": "0.50", "price_incl": "0.55"}
            ],
        )
        line.refresh_from_db()
        self.assertEqual(line.selected_options[0]["price_incl"], "0.55")

    def test_historical_line_keeps_null_snapshots(self) -> None:
        """OrderLine zonder snapshot blijft werken (NULL incl-velden)."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            total_price=Decimal("1.83"),
        )
        line.refresh_from_db()
        self.assertIsNone(line.unit_price_incl)
        self.assertIsNone(line.custom_text_fee_incl)
