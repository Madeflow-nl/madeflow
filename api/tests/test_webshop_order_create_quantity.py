"""Tests voor de per-regel aantal-cap aan de checkout-deur.

De DRF-serializer wijst quantity boven MAX_QUANTITY_PER_LINE af. De
fail-closed service-laag wordt apart getest in orders/tests_order_create.py
(QuantityCapTests).
"""

from __future__ import annotations

from typing import Any

from django.test import SimpleTestCase

from api.serializers.selfservice_order import SelfServiceLineSerializer, SelfServiceOrderSerializer
from api.serializers.webshop_order import OrderCreateSerializer, OrderLineInputSerializer
from core.constants import MAX_LINES_PER_ORDER, MAX_QUANTITY_PER_LINE
from core.test_base import MadeFlowTestCase
from orders.api.order_edit_serializers import OrderLineUpdateSerializer


class OrderLineQuantityCapTests(SimpleTestCase):
    """Veld-validatie op OrderLineInputSerializer.quantity (geen DB nodig)."""

    def test_quantity_at_cap_is_valid(self) -> None:
        """quantity == MAX_QUANTITY_PER_LINE is geldig en blijft een int."""
        serializer = OrderLineInputSerializer(
            data={"product_id": 1, "quantity": MAX_QUANTITY_PER_LINE}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["quantity"], MAX_QUANTITY_PER_LINE)

    def test_quantity_above_cap_is_invalid(self) -> None:
        """quantity boven de cap -> is_valid() False met fout op 'quantity'."""
        serializer = OrderLineInputSerializer(
            data={"product_id": 1, "quantity": MAX_QUANTITY_PER_LINE + 1}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("quantity", serializer.errors)

    def test_quantity_below_minimum_is_invalid(self) -> None:
        """De bestaande ondergrens (min_value=1) blijft gehandhaafd."""
        serializer = OrderLineInputSerializer(data={"product_id": 1, "quantity": 0})
        self.assertFalse(serializer.is_valid())
        self.assertIn("quantity", serializer.errors)


class OrderLinesCountCapTests(MadeFlowTestCase):
    """Aantal regels en opties per bestelling is begrensd (M-02: geen duizenden regels)."""

    def _regels(self, aantal: int, **extra: Any) -> list[dict[str, Any]]:
        return [{"product_id": 1, "quantity": 1, **extra} for _ in range(aantal)]

    def test_webshop_checkout_te_veel_regels(self) -> None:
        serializer = OrderCreateSerializer(data={"lines": self._regels(MAX_LINES_PER_ORDER + 1)})
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_webshop_checkout_op_de_grens_geen_regelfout(self) -> None:
        serializer = OrderCreateSerializer(data={"lines": self._regels(MAX_LINES_PER_ORDER)})
        serializer.is_valid()
        self.assertNotIn("lines", serializer.errors)

    def test_te_veel_opties_per_regel(self) -> None:
        opties = list(range(1, MAX_LINES_PER_ORDER + 2))
        for serializer_cls in (OrderLineInputSerializer, SelfServiceLineSerializer):
            with self.subTest(serializer=serializer_cls.__name__):
                s = serializer_cls(
                    data={"product_id": 1, "quantity": 1, "selected_option_ids": opties}
                )
                self.assertFalse(s.is_valid())
                self.assertIn("selected_option_ids", s.errors)

    def test_te_veel_getoonde_opties(self) -> None:
        getoond = [
            {"option_id": i, "language": "nl", "version": 1}
            for i in range(1, MAX_LINES_PER_ORDER + 2)
        ]
        s = OrderLineInputSerializer(
            data={
                "product_id": 1,
                "quantity": 1,
                "selected_option_ids": [g["option_id"] for g in getoond],
                "shown_options": getoond,
            }
        )
        self.assertFalse(s.is_valid())
        self.assertIn("shown_options", s.errors)

    def test_ophaalpunt_te_veel_regels(self) -> None:
        s = SelfServiceOrderSerializer(data={"lines": self._regels(MAX_LINES_PER_ORDER + 1)})
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_bestelling_wijzigen_te_veel_regels(self) -> None:
        s = OrderLineUpdateSerializer(data={"lines": self._regels(MAX_LINES_PER_ORDER + 1)})
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)
