"""Tests: factuur- en creditregels leggen hun grootboekcode vast (COMMIT_4a).

De code komt uit ``accounting_lines.ledger_category_for_line``, dezelfde bron als de
dagomzet, zodat factuur en dagomzet per regel op hetzelfde grootboek landen.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.accounting_lines import ledger_category_for_line
from orders.services.credit_note_service import _build_credit_line_items
from orders.services.invoice_service import _build_line_items_snapshot
from products.models import Product, ProductCategory


class InvoiceLedgerSnapshotTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.brood.categories.add(
            ProductCategory.objects.create(tenant=self.tenant, name="Brood", ledger_category="8001")
        )
        self.los = Product.objects.create(
            tenant=self.tenant, name="Los", vat_category=self.vat_laag
        )
        self.verzending = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            vat_category=self.vat_laag,
            is_shipping_fee=True,
        )

    def _order(self, number: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number=number,
            order_date=timezone.make_aware(datetime(2026, 10, 1, 9, 0)),
            pickup_date=date(2026, 10, 1),
            status="processing",
            payment_method="on_account",
            total=Decimal("0.00"),
        )

    def _line(self, order: Order, product: Product | None, ledger: str = "") -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=2,
            unit_price=Decimal("1.00"),
            total_price=Decimal("2.00"),
            total_tax=Decimal("0.18"),
            tax_rate=Decimal("0.0900"),
            line_description="" if product else "Statiegeld",
            ledger_category=ledger,
        )

    def test_resolver_order_of_precedence(self) -> None:
        order = self._order("1")
        self.assertEqual(ledger_category_for_line(self._line(order, None, ledger="8002")), "8002")
        self.assertEqual(ledger_category_for_line(self._line(order, self.verzending)), "8010")
        self.assertEqual(ledger_category_for_line(self._line(order, self.brood)), "8001")
        self.assertEqual(ledger_category_for_line(self._line(order, self.los)), "0000")

    def test_snapshot_carries_ledger_category_per_line(self) -> None:
        order = self._order("2")
        self._line(order, self.brood)
        self._line(order, self.verzending)
        self._line(order, None, ledger="8002")
        self._line(order, self.los)
        items = _build_line_items_snapshot([order])
        self.assertEqual(
            [item["ledger_category"] for item in items], ["8001", "8010", "8002", "0000"]
        )

    def test_order_header_has_no_ledger_category(self) -> None:
        first, second = self._order("3"), self._order("4")
        self._line(first, self.brood)
        self._line(second, self.brood)
        items = _build_line_items_snapshot([first, second])
        headers = [item for item in items if item.get("type") == "order_header"]
        self.assertEqual(len(headers), 2)
        self.assertTrue(all("ledger_category" not in header for header in headers))

    def test_credit_line_takes_ledger_category_from_original(self) -> None:
        order = self._order("5")
        self._line(order, self.brood)
        items = _build_line_items_snapshot([order])
        credit = _build_credit_line_items(items, [{"line_index": 0, "new_quantity": 0}])
        self.assertEqual(credit[0]["ledger_category"], "8001")

    def test_credit_line_without_key_on_old_snapshot_stays_without_key(self) -> None:
        order = self._order("6")
        self._line(order, self.brood)
        items = _build_line_items_snapshot([order])
        del items[0]["ledger_category"]
        credit = _build_credit_line_items(items, [{"line_index": 0, "new_quantity": 0}])
        self.assertNotIn("ledger_category", credit[0])
