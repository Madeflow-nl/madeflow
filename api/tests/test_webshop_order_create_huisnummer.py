"""Bij post eerst postcode en huisnummer; huisnummer verplicht (docs/features/checkout-post.md, punt 6)."""

from __future__ import annotations

from datetime import time
from typing import Any
from unittest.mock import MagicMock, patch

from api.serializers.webshop_order import HUISNUMMER_MIST
from api.tests._base import OrderCreateEndpointTestBase
from core.test_base import FrozenTimeMixin
from orders.models import Order


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class HuisnummerPostTests(FrozenTimeMixin, OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save()

    def _data(self, straat: str = "Mariënhoven", **delen: Any) -> dict[str, Any]:
        data = self._delivery_order_data()
        data.pop("delivery_date")
        data.update(shipping_address_1=straat, shipping_postcode="6721SV", shipping_city="Bennekom")
        data.update(delen)
        return data

    def _post(self, data: dict[str, Any]) -> Any:
        return self.client.post("/api/orders/", data, format="json")

    def test_delen_op_de_order_en_adresregel_samengesteld(self, _t: MagicMock) -> None:
        response = self._post(
            self._data(shipping_house_number="6", shipping_house_number_suffix="a")
        )
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(
            (
                order.shipping_street,
                order.shipping_house_number,
                order.shipping_house_number_suffix,
            ),
            ("Mariënhoven", "6", "a"),
        )
        self.assertEqual(order.shipping_address_1, "Mariënhoven 6 a")

    def test_aangepaste_straat_wint(self, _t: MagicMock) -> None:
        response = self._post(self._data("Mariënhoven (achterom)", shipping_house_number="6"))
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.shipping_street, "Mariënhoven (achterom)")

    def test_huisnummer_ook_in_de_straat_niet_dubbel(self, _t: MagicMock) -> None:
        for straat, toevoeging, verwacht in (
            ("Dorpsstraat 12", "", "Dorpsstraat 12"),
            ("Dorpsstraat 12a", "a", "Dorpsstraat 12 a"),
            ("Dorpsstraat 12 - A", "a", "Dorpsstraat 12 a"),
            ("Dorpsstraat 12a", "", "Dorpsstraat 12 a"),
            ("Dorpsstraat 12 A", "", "Dorpsstraat 12 A"),
            ("Plein 1944", "", "Plein 1944 12"),
            ("Dorpsstraat 112", "", "Dorpsstraat 112 12"),
        ):
            with self.subTest(straat=straat):
                response = self._post(
                    self._data(
                        straat, shipping_house_number="12", shipping_house_number_suffix=toevoeging
                    )
                )
                self.assertEqual(response.status_code, 201, response.content)
                order = Order.objects.get(order_number=response.json()["order_number"])
                self.assertEqual(order.shipping_address_1, verwacht)

    def test_leeg_huisnummer_bij_post_400(self, _t: MagicMock) -> None:
        response = self._post(self._data(shipping_house_number=""))
        self.assertEqual(response.status_code, 400)
        self.assertIn(HUISNUMMER_MIST, str(response.json()))
        self.assertFalse(Order.objects.exists())

    def test_order_186_postcode_in_het_adresveld_kan_niet_meer(self, _t: MagicMock) -> None:
        """Oude client met "Mariënhoven 6721SV": geen stille order zonder huisnummer."""
        response = self._post(self._data("Mariënhoven 6721SV"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_onzin_huisnummer_of_toevoeging_400(self, _t: MagicMock) -> None:
        for delen in (
            {"shipping_house_number": "0"},
            {"shipping_house_number": "12a"},
            {"shipping_house_number": "123456"},
            {"shipping_house_number": "6", "shipping_house_number_suffix": "<script>"},
            {"shipping_house_number": "6", "shipping_house_number_suffix": "a" * 11},
        ):
            with self.subTest(delen=delen):
                self.assertEqual(self._post(self._data(**delen)).status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_oude_client_een_regel_werkt_nog(self, _t: MagicMock) -> None:
        response = self._post(self._data("Mariënhoven 6"))
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.shipping_house_number, "6")

    def test_eigen_bezorging_zonder_huisnummer_zoals_nu(self, _t: MagicMock) -> None:
        self.tenant.bezorgdag_kiezen = True
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        data = self._data("Bij de kerk", delivery_date="2026-05-08")
        response = self._post(data)
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertIsNone(order.shipping_house_number)
        self.assertEqual(order.shipping_address_1, "Bij de kerk")

    def test_bevestigd_voorstel_zonder_nummer_400(self, _t: MagicMock) -> None:
        """Klant bevestigt "Mariënhoven" zonder nummer: vroeger een order zonder huisnummer."""
        response = self._post(self._data(shipping_address_bevestigd=True))
        self.assertEqual(response.status_code, 400)
        self.assertIn(HUISNUMMER_MIST, str(response.json()))
