"""De orderregelschrijver bewaart exact wat de gedeelde prijsberekening rekent (COMMIT_20)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.order_create import OrderLineInput
from orders.services.order_line_pricing import _price_product_line
from orders.services.order_line_writer import (
    _create_order_line,
    _create_order_lines,
    _update_order_totals,
)
from products.models import Product, ProductOption, ProductPrice


class OrderLineWriterTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            vat_category=self.vat_laag,
            allows_custom_text=True,
            custom_text_fee=Decimal("1.00"),
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("2.00")
        )
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def test_line_matches_shared_pricing_and_keeps_text(self) -> None:
        expected = _price_product_line(
            self.product, 3, self.price_category, [self.option.id], "Voor opa"
        )

        line = _create_order_line(
            self.order,
            self.product,
            3,
            self.price_category,
            [self.option.id],
            custom_text="Voor opa",
        )
        line.refresh_from_db()

        self.assertEqual(line.unit_price, expected.unit_price)
        self.assertEqual(line.unit_price_incl, expected.unit_price_incl)
        self.assertEqual(line.total_price, expected.total_price)
        self.assertEqual(line.total_tax, expected.total_tax)
        self.assertEqual(line.tax_rate, expected.tax_rate)
        self.assertEqual(line.selected_options, expected.selected_options)
        self.assertEqual(line.custom_text_fee_incl, expected.custom_text_fee_incl)
        self.assertEqual(line.custom_text, "Voor opa")
        self.assertEqual(line.custom_text_fee, Decimal("1.00"))

    def test_lines_and_totals_follow_the_inputs(self) -> None:
        lines = [
            OrderLineInput(product_id=self.product.id, quantity=2),
            OrderLineInput(product_id=self.product.id, quantity=1),
        ]

        _create_order_lines(
            self.order,
            lines,
            {self.product.id: self.product},
            self.price_category,
            None,
            None,
        )
        _update_order_totals(self.order)
        self.order.refresh_from_db()

        self.assertEqual(self.order.lines.count(), 2)
        self.assertEqual(self.order.total, Decimal("6.54"))
