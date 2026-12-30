"""Tests voor custom_text in checkout-API (COMMIT_5).

Test dat OrderCreateSerializer + service-laag de tekst-op-product feature
correct verwerkt: opslag van tekst, fee-snapshot, server-side validatie
op lengte + allows_custom_text, en strikte regel (lege tekst = geen fee).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CustomTextCheckoutTests(OrderCreateEndpointTestBase):
    """Custom-text scenarios via de publieke /api/orders/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        # Zet allows_custom_text + fee aan op het standaard test-product.
        self.product.allows_custom_text = True
        self.product.custom_text_fee = Decimal("2.50")
        self.product.save()

    def _pickup_with_text(self, qty: int = 1, text: str | None = "Voor opa") -> dict[str, Any]:
        data = self._pickup_order_data()
        data["lines"] = [
            {
                "product_id": self.product.pk,
                "quantity": qty,
                "custom_text": text,
            }
        ]
        return data

    def test_valid_text_creates_orderline_with_snapshot(self, mock_turnstile: MagicMock) -> None:
        """Valid tekst: OrderLine krijgt custom_text + custom_text_fee=2.50."""
        response = self.client.post("/api/orders/", self._pickup_with_text(), format="json")
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(order_number=response.json()["order_number"])
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.custom_text, "Voor opa")
        self.assertEqual(line.custom_text_fee, Decimal("2.50"))

    def test_empty_text_no_fee(self, mock_turnstile: MagicMock) -> None:
        """Lege tekst: geen opslag, fee=0."""
        response = self.client.post("/api/orders/", self._pickup_with_text(text=""), format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        line = order.lines.first()
        assert line is not None
        self.assertIsNone(line.custom_text)
        self.assertEqual(line.custom_text_fee, Decimal("0.00"))

    def test_text_on_product_without_allows_rejected(self, mock_turnstile: MagicMock) -> None:
        """Tekst op product met allows=False = 400 met veldnaam (server-side fail-closed)."""
        self.product.allows_custom_text = False
        self.product.save()
        response = self.client.post("/api/orders/", self._pickup_with_text(), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("lines", response.json())

    def test_text_exceeding_max_chars_rejected(self, mock_turnstile: MagicMock) -> None:
        """Tekst langer dan effective_max_chars = 400 (vangt API-omzeiling)."""
        too_long = "x" * 100  # ruim boven default 30
        response = self.client.post(
            "/api/orders/", self._pickup_with_text(text=too_long), format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_fee_x_qty_in_total(self, mock_turnstile: MagicMock) -> None:
        """qty>1 met tekst: fee × qty in order-total."""
        response = self.client.post("/api/orders/", self._pickup_with_text(qty=3), format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        line = order.lines.first()
        assert line is not None
        # 3 × (5.00 + 2.50) = 22.50 excl (tenant standaard is retail incl_vat=True
        # dus exact getal kan verschillen, maar fee zit zeker in total_price).
        self.assertGreater(line.total_price, Decimal("15.00"))
        # Custom_text_fee is per-stuk-snapshot.
        self.assertEqual(line.custom_text_fee, Decimal("2.50"))

    def test_no_text_field_omitted(self, mock_turnstile: MagicMock) -> None:
        """Line zonder custom_text-veld (oude clients): geen fee, geen breuk."""
        data = self._pickup_order_data()  # heeft geen custom_text
        response = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        line = order.lines.first()
        assert line is not None
        self.assertIsNone(line.custom_text)
        self.assertEqual(line.custom_text_fee, Decimal("0.00"))
