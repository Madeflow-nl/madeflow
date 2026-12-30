"""Tests voor orders.services.vat_mode.order_prices_include_vat.

Bepaalt de btw-stand (incl/B2C vs excl/B2B) van een order. Primair via
OrderLine.unit_price_incl (bevroren bestelmoment), met fallback op de
prijscategorie van de klant.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.services.vat_mode import order_prices_include_vat
from products.models import PriceCategory, Product


class OrderPricesIncludeVatTests(MadeFlowTestCase):
    """Stand-bepaling per order."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-VATMODE",
            is_active=True,
            vat_category=self.vat_laag,
        )

    def _make_order(self, customer: Customer) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )

    def _add_line(self, order: Order, *, unit_price_incl: Decimal | None) -> None:
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.83"),
            unit_price_incl=unit_price_incl,
            total_price=Decimal("1.83"),
            total_tax=Decimal("0.17"),
            tax_rate=Decimal("0.0900"),
        )

    def test_b2c_line_with_incl_snapshot_returns_true(self) -> None:
        """Een regel met unit_price_incl gevuld = B2C, primair signaal."""
        order = self._make_order(self.customer)
        self._add_line(order, unit_price_incl=Decimal("2.00"))
        self.assertTrue(order_prices_include_vat(order))

    def test_no_incl_line_falls_back_to_category_b2c(self) -> None:
        """Geen incl-regel + retail-klant (display_incl_vat=True) -> True via fallback."""
        order = self._make_order(self.customer)  # self.customer = retail (B2C)
        self._add_line(order, unit_price_incl=None)
        self.assertTrue(order_prices_include_vat(order))

    def test_no_incl_line_b2b_category_returns_false(self) -> None:
        """Geen incl-regel + zakelijke klant (display_incl_vat=False) -> False."""
        wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )
        b2b_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            email="zakelijk@example.com",
            price_category=wholesale,
        )
        order = self._make_order(b2b_customer)
        self._add_line(order, unit_price_incl=None)
        self.assertFalse(order_prices_include_vat(order))
