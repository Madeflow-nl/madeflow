"""Adres in één regel bij de webshop-checkout: splitsen, navragen bij twijfel."""

from __future__ import annotations

from datetime import time
from typing import Any
from unittest.mock import MagicMock, patch

from api.tests._base import OrderCreateEndpointTestBase
from core.test_base import FrozenTimeMixin
from orders.models import Order


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class AdresPostTests(FrozenTimeMixin, OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save()

    def _data(self, regel: str, **extra: Any) -> dict[str, Any]:
        data = self._delivery_order_data()
        data.pop("delivery_date")
        data["shipping_address_1"] = regel
        data.update(extra)
        return data

    def _order(self, response: Any) -> Order:
        self.assertEqual(response.status_code, 201, response.content)
        return Order.objects.get(order_number=response.json()["order_number"])

    def test_zeker_adres_delen_op_order(self, _t: MagicMock) -> None:
        order = self._order(
            self.client.post("/api/orders/", self._data("Dorpsstraat 12a"), format="json")
        )
        self.assertEqual(
            (
                order.shipping_street,
                order.shipping_house_number,
                order.shipping_house_number_suffix,
            ),
            ("Dorpsstraat", "12", "a"),
        )
        self.assertEqual(order.shipping_address_1, "Dorpsstraat 12a")

    def test_twijfel_zonder_bevestiging_400_met_voorstel(self, _t: MagicMock) -> None:
        response = self.client.post(
            "/api/orders/", self._data("Dorpsstraat 12 achterom"), format="json"
        )
        self.assertEqual(response.status_code, 400)
        body = response.json()
        fouten = body.get("errors", body)
        self.assertIn("Klopt dit: Dorpsstraat 12 achterom?", str(fouten))
        self.assertIn("adres_voorstel", str(fouten))
        self.assertFalse(Order.objects.exists())

    def test_twijfel_met_bevestiging_slaat_voorstel_op(self, _t: MagicMock) -> None:
        data = self._data(
            "Dorpsstraat 12 achterom",
            shipping_address_bevestigd=True,
            shipping_street="Nepstraat",
            shipping_house_number="999",
        )
        order = self._order(self.client.post("/api/orders/", data, format="json"))
        self.assertEqual(order.shipping_street, "Dorpsstraat")
        self.assertEqual(order.shipping_house_number, "12")
        self.assertEqual(order.shipping_house_number_suffix, "achterom")

    def test_gewone_bezorging_twijfel_geen_fout(self, _t: MagicMock) -> None:
        self.tenant.bezorgdag_kiezen = True
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        data = self._data("Dorpsstraat 12 achterom", delivery_date="2026-05-08")
        order = self._order(self.client.post("/api/orders/", data, format="json"))
        self.assertIsNone(order.shipping_house_number)
        self.assertEqual(order.shipping_address_1, "Dorpsstraat 12 achterom")

    def test_gewone_bezorging_zeker_vult_delen(self, _t: MagicMock) -> None:
        self.tenant.bezorgdag_kiezen = True
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        data = self._data("Kerkstraat 5 hs", delivery_date="2026-05-08")
        order = self._order(self.client.post("/api/orders/", data, format="json"))
        self.assertEqual(order.shipping_house_number_suffix, "hs")

    def test_afhalen_ongewijzigd(self, _t: MagicMock) -> None:
        order = self._order(
            self.client.post(
                "/api/orders/",
                {**self._pickup_order_data(), "pickup_date": "2026-05-13"},
                format="json",
            )
        )
        self.assertIsNone(order.shipping_street)
