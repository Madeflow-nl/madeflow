"""Bijbetalen houdt ontvangen bedrag, opgeslagen btw en ordertotaal gelijk."""

from __future__ import annotations

from decimal import Decimal
from typing import cast
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.customer_line_pricing import price_customer_lines
from payments.models import Payment
from payments.services_modification import (
    _calculate_diff,
    create_modification_payment,
    promote_pending_modification,
)
from products.models import Product, ProductPrice


class ModificationAmountsTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        settings = self.tenant.payment_settings
        settings.min_online_payment_amount = Decimal("1.00")
        settings.save(update_fields=["min_online_payment_amount"])
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="amt", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("10")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            fulfilment_type="counter",
            total=Decimal("21.80"),
            total_tax=Decimal("1.80"),
            payment_method="mollie",
        )
        # De bestelling zelf is betaald: alleen dan is een bijbetaling aan de orde.
        Payment.objects.create(order=self.order, amount=Decimal("21.80"), status="paid")
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("10"),
            unit_price_incl=Decimal("10.90"),
            total_price=Decimal("20"),
            total_tax=Decimal("1.80"),
            tax_rate=Decimal("0.09"),
        )

    def _pay(self, lines: list[tuple[int, int]]) -> Decimal:
        with patch("payments.services.PaymentService") as service:
            payment = Payment.objects.create(
                order=self.order, amount=Decimal("10.90"), mollie_payment_id=f"tr_{self.order.pk}"
            )
            service.return_value.create_payment.return_value = (
                payment,
                "https://example.invalid/checkout",
            )
            create_modification_payment(self.order, lines)
            return cast(Decimal, service.return_value.create_payment.call_args.kwargs["amount"])

    def test_price_customer_lines_en_bijbetaling_gebruiken_inclusief_btw(self) -> None:
        self.assertEqual(_calculate_diff(self.order, [(self.product.pk, 3)]), Decimal("10.90"))
        self.assertEqual(price_customer_lines(self.order, [(self.product.pk, 3)])["total"], "32.70")
        self.assertEqual(self._pay([(self.product.pk, 3)]), Decimal("10.90"))
        promote_pending_modification(self.order)
        self.order.refresh_from_db()
        self.line.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("32.70"))
        self.assertEqual(self.line.total_tax, Decimal("2.70"))
        promote_pending_modification(self.order)
        self.assertEqual(self.order.total, Decimal("32.70"))

    def test_nieuwe_prijs_tijdens_betalen_verandert_afspraak_niet(self) -> None:
        second = Product.objects.create(
            tenant=self.tenant, name="Taart", sku="amt2", vat_category=self.vat_laag
        )
        price = ProductPrice.objects.create(
            product=second, category=self.price_category, price=Decimal("40")
        )
        amount = self._pay([(second.pk, 1)])
        price.price = Decimal("50")
        price.save(update_fields=["price"])
        promote_pending_modification(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("21.80") + amount)
        self.assertEqual(self.order.total, Decimal("43.60"))
        self.assertFalse(self.order.lines.filter(product=self.product).exists())

    def test_dubbele_productregels_worden_niet_stil_samengevoegd(self) -> None:
        with self.assertRaises(ValueError):
            price_customer_lines(self.order, [(self.product.pk, 1), (self.product.pk, 2)])

    def test_opgeslagen_inclusieve_prijs_blijft_twee_euro(self) -> None:
        self.line.quantity = 1
        self.line.unit_price = self.line.total_price = Decimal("1.83")
        self.line.unit_price_incl = Decimal("2.00")
        self.line.total_tax = Decimal("0.17")
        self.line.save()
        self.order.recalculate_totals()
        self.assertEqual(self.order.total, Decimal("2.00"))
        self.assertEqual(self._pay([(self.product.pk, 2)]), Decimal("2.00"))
        promote_pending_modification(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("4.00"))

    def test_ongewijzigde_regel_behoudt_inclusieve_afspraak_met_toeslag(self) -> None:
        self.line.quantity = 1
        self.line.unit_price = self.line.total_price = Decimal("1.83")
        self.line.unit_price_incl = Decimal("1.50")  # base-only, toeslag zit in regeltotaal
        self.line.total_tax = Decimal("0.17")
        self.line.save()
        self.order.recalculate_totals()
        second = Product.objects.create(
            tenant=self.tenant, name="Extra", sku="amt3", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=second, category=self.price_category, price=Decimal("10")
        )
        self.assertEqual(self._pay([(self.product.pk, 1), (second.pk, 1)]), Decimal("10.90"))
        promote_pending_modification(self.order)
        self.order.refresh_from_db()
        self.line.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("12.90"))
        self.assertEqual(self.line.total_price + self.line.total_tax, Decimal("2.00"))
