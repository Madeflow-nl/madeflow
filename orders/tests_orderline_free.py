"""Tests voor OrderLine product-loos (vrije regel / los bedrag).

Schema + storage van COMMIT_1: product mag NULL, line_description en
ledger_category bestaan en zijn nullable, en __str__ crasht niet zonder product.
De service die zulke regels aanmaakt komt in latere commits; hier puur model-niveau.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product


class OrderLineFreeSchemaTests(MadeFlowTestCase):
    """Schema-tests: product nullable, line_description + ledger_category nullable."""

    def test_product_field_is_nullable(self) -> None:
        """OrderLine.product mag NULL zijn (vrije regel zonder catalogusproduct)."""
        field = OrderLine._meta.get_field("product")
        self.assertTrue(field.null)
        self.assertTrue(field.blank)

    def test_product_fk_blijft_protect(self) -> None:
        """on_delete blijft PROTECT: nullable maken raakt de bescherming niet."""
        from django.db import models

        field = OrderLine._meta.get_field("product")
        self.assertEqual(field.remote_field.on_delete, models.PROTECT)

    def test_line_description_field_exists_and_nullable(self) -> None:
        """line_description bestaat, is nullable en max_length 200."""
        field = OrderLine._meta.get_field("line_description")
        self.assertTrue(field.null)
        self.assertTrue(field.blank)
        self.assertEqual(field.max_length, 200)

    def test_ledger_category_field_exists_and_nullable(self) -> None:
        """ledger_category bestaat, is nullable en max_length 50 (matcht de bron)."""
        field = OrderLine._meta.get_field("ledger_category")
        self.assertTrue(field.null)
        self.assertTrue(field.blank)
        self.assertEqual(field.max_length, 50)


class OrderLineFreeStorageTests(MadeFlowTestCase):
    """Schrijf-tests: een vrije regel kan op modelniveau bestaan; productregel onveranderd."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Gewoon Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Vrije Klant",
            price_category=self.price_category,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date="2026-06-15",
            total=Decimal("2.50"),
        )

    def test_can_store_free_line_without_product(self) -> None:
        """OrderLine met product=None + line_description + tax_rate + ledger_category."""
        line = OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("2.293578"),
            total_price=Decimal("2.29"),
            tax_rate=Decimal("0.0900"),
            line_description="Statiegeld",
            ledger_category="8001",
        )
        line.refresh_from_db()
        self.assertIsNone(line.product)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.ledger_category, "8001")
        self.assertEqual(line.tax_rate, Decimal("0.0900"))

    def test_str_free_line_uses_line_description(self) -> None:
        """__str__ valt terug op line_description zonder product (geen crash)."""
        line = OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("2.293578"),
            total_price=Decimal("2.29"),
            line_description="Diversen 9%",
        )
        self.assertIn("Diversen 9%", str(line))

    def test_str_free_line_without_description_falls_back(self) -> None:
        """__str__ zonder product en zonder label valt terug op 'vrij bedrag'."""
        line = OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("5.000000"),
            total_price=Decimal("5.00"),
        )
        self.assertIn("vrij bedrag", str(line))

    def test_product_line_unchanged(self) -> None:
        """Bestaande productregel blijft werken; __str__ toont de productnaam."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("1.146789"),
            total_price=Decimal("2.29"),
            tax_rate=Decimal("0.0900"),
        )
        line.refresh_from_db()
        self.assertEqual(line.product, self.product)
        self.assertIsNone(line.line_description)
        self.assertIsNone(line.ledger_category)
        self.assertIn("Gewoon Brood", str(line))
