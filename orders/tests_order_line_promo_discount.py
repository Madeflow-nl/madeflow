"""Het bevroren kortingsdeel van een regel (actiekorting) telt mee in het getoonde regeltotaal."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product


class OrderLinePromoDiscountTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Spelt")
        self.order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )

    def line(self, **overrides: object) -> OrderLine:
        fields: dict[str, object] = {
            "order": self.order,
            "product": self.product,
            "quantity": 3,
            "unit_price": Decimal("4.587156"),
            "unit_price_incl": Decimal("5.00"),
            "total_price": Decimal("13.76"),
            "total_tax": Decimal("1.24"),
            "tax_rate": Decimal("0.0900"),
        }
        fields.update(overrides)
        return OrderLine.objects.create(**fields)

    def test_default_is_zero_and_display_total_is_unchanged(self) -> None:
        line = self.line()
        line.refresh_from_db()
        self.assertEqual(line.promo_discount, Decimal("0.00"))
        self.assertEqual(line.display_total_incl_vat, Decimal("15.00"))

    def test_display_total_subtracts_the_frozen_discount(self) -> None:
        # € 1,87 korting over 3 broden: stukprijs blijft € 5,00, regeltotaal € 13,13.
        line = self.line(
            total_price=Decimal("12.05"), total_tax=Decimal("1.08"), promo_discount=Decimal("1.87")
        )
        self.assertEqual(line.unit_price_incl_vat, Decimal("5.00"))
        self.assertEqual(line.display_total_incl_vat, Decimal("13.13"))
        self.assertEqual(line.display_total_incl_vat, line.line_total_incl_vat)

    def test_negative_discount_is_refused(self) -> None:
        line = self.line()
        line.promo_discount = Decimal("-0.01")
        with self.assertRaises(ValidationError):
            line.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderLine.objects.filter(pk=line.pk).update(promo_discount=Decimal("-0.01"))
