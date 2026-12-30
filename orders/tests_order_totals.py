"""Tests for Order.recalculate_totals()."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import PriceCategory, Product


class RecalculateTotalsTests(MadeFlowTestCase):
    """Test Order.recalculate_totals() methode."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            total=Decimal("0.00"),
            order_date=timezone.now(),
            payment_method="cod",
        )

    def test_recalculate_after_adding_line(self) -> None:
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.00"),
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.54"),
            tax_rate=Decimal("0.09"),
        )
        self.order.recalculate_totals()
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("6.54"))
        self.assertEqual(self.order.total_tax, Decimal("0.54"))

    def test_recalculate_after_removing_line(self) -> None:
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.09"),
        )
        self.order.recalculate_totals()
        self.assertEqual(self.order.total, Decimal("5.45"))

        line.delete()
        self.order.recalculate_totals()
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("0.00"))
        self.assertEqual(self.order.total_tax, Decimal("0.00"))

    def test_recalculate_empty_order(self) -> None:
        self.order.recalculate_totals()
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("0.00"))
        self.assertEqual(self.order.total_tax, Decimal("0.00"))

    def test_recalculate_multiple_lines(self) -> None:
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.27"),
            tax_rate=Decimal("0.09"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.09"),
        )
        self.order.recalculate_totals()
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("8.72"))
        self.assertEqual(self.order.total_tax, Decimal("0.72"))

    def test_recalculate_with_null_total_tax_line(self) -> None:
        """Een lijn met total_tax=NULL telt gewoon mee in de per-tarief-btw.

        De centrale module groepeert per tarief over de grondslag, niet over de
        opgeslagen per-regel total_tax. Een NULL total_tax (telt als 0 voor de
        incl-grondslag) laat de lijn dus NIET uit de berekening vallen: het
        bedrag draagt bij aan de per-tarief-btw via zijn tax_rate. De klant is
        retail (incl-stand), dus de regelbedragen zijn incl: 4,36 + 2,50 = 6,86,
        btw = 6,86 * 9/109 = 0,57. (Onder de oude per-regel-som was de btw 0,36.)
        """
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("4.00"),
            total_price=Decimal("4.00"),
            total_tax=Decimal("0.36"),
            tax_rate=Decimal("0.09"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50"),
            total_tax=None,
            tax_rate=Decimal("0.09"),
        )
        self.order.recalculate_totals()
        self.order.refresh_from_db()
        self.assertEqual(self.order.total, Decimal("6.86"))
        self.assertEqual(self.order.total_tax, Decimal("0.57"))

    def test_recalculate_preserves_exact_decimal_precision_in_memory(self) -> None:
        """Regression: in-memory self.total moet 2 decimalen hebben, geen raw precisie.

        Zonder output_field=DecimalField(decimal_places=2) op de Sum expressie
        geeft de aggregate een Decimal met raw precisie terug
        (Decimal("31.9600000000000") ipv Decimal("31.96")). De DB-kolom is
        decimal_places=2 dus een refresh_from_db() maakt het alsnog rond,
        maar het in-memory object houdt tot die refresh de rare precisie
        vast. Die test expliciet zonder refresh_from_db.
        """
        for _ in range(3):
            OrderLine.objects.create(
                order=self.order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("9.78"),
                total_price=Decimal("9.78"),
                total_tax=Decimal("0.88"),
                tax_rate=Decimal("0.09"),
            )
        self.order.recalculate_totals()
        # Bewust GEEN refresh_from_db, we testen de in-memory staat.
        self.assertEqual(self.order.total, Decimal("31.98"))
        self.assertEqual(self.order.total_tax, Decimal("2.64"))
        # Harde precisie-assertie: de string-representatie mag geen trailing
        # nullen na de 2 decimalen hebben.
        self.assertEqual(str(self.order.total), "31.98")
        self.assertEqual(str(self.order.total_tax), "2.64")


class RecalculateTotalsStandTests(MadeFlowTestCase):
    """Order-totalen per tarief in beide standen (B2B excl, B2C incl)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _order(self, customer: Customer) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="completed",
            total=Decimal("0.00"),
            order_date=timezone.now(),
            payment_method="cod",
        )

    def test_b2b_total_per_rate_not_per_line(self) -> None:
        """B2B (excl): twee 0,61-regels @ 9% -> per tarief 0,11 (niet 2x0,05=0,10)."""
        wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )
        b2b = Customer.objects.create(
            tenant=self.tenant, name="Zakelijk", email="z@example.com", price_category=wholesale
        )
        order = self._order(b2b)
        for _ in range(2):
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("0.61"),
                total_price=Decimal("0.61"),
                total_tax=Decimal("0.05"),
                tax_rate=Decimal("0.09"),
            )
        order.recalculate_totals()
        order.refresh_from_db()
        self.assertEqual(order.total_tax, Decimal("0.11"))  # 1,22 * 9% = 0,1098 -> 0,11
        self.assertEqual(order.total, Decimal("1.33"))  # 1,22 + 0,11

    def test_b2c_incl_preserves_paid_total(self) -> None:
        """B2C (incl): EUR 2,00-regel (unit_price_incl gezet) blijft 2,00, btw 0,17."""
        order = self._order(self.customer)  # retail/B2C
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),  # markeert B2C
            total_price=Decimal("1.83"),
            total_tax=Decimal("0.17"),
            tax_rate=Decimal("0.09"),
        )
        order.recalculate_totals()
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("2.00"))  # niet 1,99
        self.assertEqual(order.total_tax, Decimal("0.17"))  # niet 0,16
