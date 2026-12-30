"""Prijsplan bewaart btw-snapshots en weigert producten van een andere tenant."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from orders.services.customer_line_pricing import price_customer_lines
from products.models import Product


class CustomerLinePricingTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.90"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="price-plan", vat_category=self.vat_laag
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10"),
            unit_price_incl=Decimal("10.90"),
            total_price=Decimal("10"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.09"),
        )

    def test_price_customer_lines_bewaart_tarief_ondanks_productwijziging(self) -> None:
        self.product.vat_category = None
        self.product.save(update_fields=["vat_category"])
        quote = price_customer_lines(self.order, [(self.product.pk, 3)])
        self.assertEqual(Decimal(quote["total"]), Decimal("32.70"))
        self.assertEqual(Decimal(quote["lines"][0]["total_tax"]), Decimal("2.70"))

    def test_price_customer_lines_weigert_vreemde_tenant(self) -> None:
        foreign = Product.objects.create(tenant=self.other_tenant, name="Vreemd", sku="foreign")
        with self.assertRaises(ValueError):
            price_customer_lines(self.order, [(foreign.pk, 1)])
