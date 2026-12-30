"""COMMIT_2: read-side toont line_description voor een product-loze regel +
dagomzet boekt op de ledger_category-snapshot.

Vrije regels kunnen nog niet via create_order aangemaakt worden (dat is COMMIT_5);
hier bouwen we ze op modelniveau (OrderLine.objects.create(product=None, ...)) en
testen de lezers die het vrije label moeten tonen en de grootboek-snapshot moeten
honoreren. Dekt ook de mypy-blinde plek in order_list_api (Any-getypeerde lus).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.services.daily_revenue import _get_ledger_category
from orders.services.invoice_service import _build_line_items_snapshot
from orders.services.order_edit import _serialize_order_line


class FreeLineReadSideTests(MadeFlowTestCase):
    """Een order met één vrije regel; de lezers tonen het label + boeken de snapshot."""

    def setUp(self) -> None:
        super().setUp()
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Vrije Klant",
            price_category=self.price_category,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="9100",
            order_date="2026-06-15",
            pickup_date="2026-06-15",
            fulfilment_type="pickup",
            status="processing",
            payment_method="cod",
            total=Decimal("2.50"),
        )
        self.free_line = OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("2.293578"),
            total_price=Decimal("2.29"),
            total_tax=Decimal("0.21"),
            tax_rate=Decimal("0.0900"),
            line_description="Statiegeld",
            ledger_category="8001",
        )

    def test_serialize_order_line_shows_description(self) -> None:
        """order-edit-serialisatie: product_id None, naam = line_description."""
        data = _serialize_order_line(self.free_line)
        self.assertIsNone(data["product_id"])
        self.assertEqual(data["product_name"], "Statiegeld")

    def test_invoice_snapshot_shows_description(self) -> None:
        """factuur-snapshot: vrije regel als line_description, niet als verzendregel."""
        items = _build_line_items_snapshot([self.order])
        free_item = next(it for it in items if it["product_name"] == "Statiegeld")
        self.assertFalse(free_item["is_shipping"])
        self.assertIsNone(free_item["product_id"])

    def test_ledger_category_honors_snapshot(self) -> None:
        """dagomzet: de snapshot-grootboek wint, niet de default '0000'."""
        self.assertEqual(_get_ledger_category(self.free_line), "8001")

    def test_ledger_category_falls_back_without_snapshot(self) -> None:
        """vrije regel zonder snapshot valt terug op de default-grootboek."""
        bare = OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )
        self.assertEqual(_get_ledger_category(bare), "0000")

    def test_order_list_api_shows_description_without_crash(self) -> None:
        """order_list_api-payload toont de vrije regel (regressie voor de blinde plek)."""
        response = self.client.get("/orders/api/list/?from=2026-06-15&to=2026-06-15")
        self.assertEqual(response.status_code, 200)
        item = next(i for i in response.json()["items"] if i["order_number"] == "9100")
        self.assertEqual(item["lines"][0]["name"], "Statiegeld")
        self.assertEqual(item["lines"][0]["image_url"], "")
