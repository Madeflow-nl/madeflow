"""Kassabon leest keuzes met aantal (PLAN_KEUZELIJSTEN COMMIT_16, ADR-0025)."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from kassa.services.printopdracht import _bonregel
from orders.models import OrderLine
from products.models import Product


class BonregelKeuzesTests(SimpleTestCase):
    def _regel(self, opties: list[dict[str, object]]) -> OrderLine:
        regel = OrderLine(
            quantity=1,
            unit_price=Decimal("4"),
            total_price=Decimal("4"),
            total_tax=Decimal("0"),
            selected_options=opties,
            custom_text="",
        )
        regel.product = Product(name="IJs 4 bollen")
        return regel

    def test_keuze_met_aantal(self) -> None:
        bon = _bonregel(
            self._regel(
                [
                    {"id": "1", "name": "Pistache", "price": "0", "aantal": 2},
                    {"id": "2", "name": "Mango", "price": "0", "aantal": 1},
                ]
            )
        )
        self.assertEqual(bon.opties, ("Pistache 2x", "Mango"))

    def test_oude_regel_zonder_aantal(self) -> None:
        bon = _bonregel(self._regel([{"id": "1", "name": "Gesneden", "price": "0"}]))
        self.assertEqual(bon.opties, ("Gesneden",))
