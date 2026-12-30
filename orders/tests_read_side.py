"""Tests voor read-side switchover na COMMIT_8.

Lezers van OrderLine incl-bedragen gebruiken property (kolom-met-fallback),
niet rauwe kolom. Plus `get_option_price_incl` helper voor selected_options.

Demonstratie dat historische orders (NULL snapshots) blijven werken via
forward-formule fallback, en nieuwe orders snapshot-waarde tonen.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.utils import get_option_price_incl
from products.models import Product


class GetOptionPriceInclTests(MadeFlowTestCase):
    """Helper get_option_price_incl: snapshot wins, fallback voor historisch."""

    def test_snapshot_present_returns_snapshot(self) -> None:
        """Item met price_incl-key returnt de snapshot-waarde."""
        option = {"name": "Gesneden", "price": "0.50", "price_incl": "0.55"}
        result = get_option_price_incl(option, Decimal("0.09"))
        self.assertEqual(result, Decimal("0.55"))

    def test_snapshot_missing_falls_back_to_formula(self) -> None:
        """Historisch item zonder price_incl-key: forward-formule met ROUND_HALF_UP."""
        option = {"name": "Gesneden", "price": "0.50"}
        result = get_option_price_incl(option, Decimal("0.09"))
        # 0.50 * 1.09 = 0.545 -> 0.55 (ROUND_HALF_UP via quantize_for_display)
        self.assertEqual(result, Decimal("0.55"))

    def test_snapshot_takes_precedence_over_recalculation(self) -> None:
        """Snapshot wint zelfs als die afwijkt van fallback (klant zag dat).

        Bij latere tax-rate-wijziging zou recompute andere waarde geven, maar
        snapshot blijft wat klant ooit zag. ADR-0006 Regel 2.
        """
        option = {"name": "Gesneden", "price": "0.50", "price_incl": "0.99"}
        result = get_option_price_incl(option, Decimal("0.21"))
        # Snapshot 0.99 wins over fallback 0.50 * 1.21 = 0.605 -> 0.61
        self.assertEqual(result, Decimal("0.99"))

    def test_empty_price_returns_zero(self) -> None:
        """Item zonder price-key returnt 0."""
        option = {"name": "Gratis optie"}
        result = get_option_price_incl(option, Decimal("0.09"))
        self.assertEqual(result, Decimal("0.00"))


class PropertyFallbackForHistoricalOrdersTests(MadeFlowTestCase):
    """Bewijs dat lezers zonder code-aanrakingen historische orders blijven tonen.

    Geen template wordt gewijzigd in COMMIT_8 want alle lezers gebruiken al
    de model-property. De property leest kolom als die niet NULL is, anders
    valt hij terug op de forward-formule. Hier tonen we de invariant.
    """

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Read-side Brood", vat_category=self.vat_laag
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Read-side Klant", price_category=self.price_category
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date="2026-05-16",
            total=Decimal("2.00"),
        )

    def test_new_order_with_snapshot_uses_snapshot_for_display(self) -> None:
        """Nieuwe order: property returnt snapshot, niet recalculatie."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),
            total_price=Decimal("3.67"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.0900"),
        )
        self.assertEqual(line.unit_price_incl_vat, Decimal("2.00"))
        self.assertEqual(line.display_total_incl_vat, Decimal("4.00"))

    def test_historical_order_without_snapshot_uses_fallback(self) -> None:
        """Historische order: property valt terug op forward-formule."""
        line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("1.834862"),
            unit_price_incl=None,
            total_price=Decimal("3.67"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.0900"),
        )
        # Forward-formule: 1.834862 * 1.09 = 1.99999958 -> 2.00 (ROUND_HALF_UP)
        self.assertEqual(line.unit_price_incl_vat, Decimal("2.00"))
        self.assertEqual(line.display_total_incl_vat, Decimal("4.00"))
