"""Serializers van de open order (docs/features/checkout-post.md, punt 5)."""

from __future__ import annotations

from decimal import Decimal

from api.serializers.webshop_open_order import OpenOrderRegelSerializer, OpenOrderStandSerializer
from api.tests.test_webshop_open_order import _Opzet
from orders.services.open_order import OPEN, OpenOrderStand


class OpenOrderStandSerializerTests(_Opzet):
    def test_vervallen_order_geen_opnieuw_url(self) -> None:
        order = self._order("cancelled")
        stand = OpenOrderStand(
            toestand="vervallen",
            order=order,
            checkout_url=None,
            regels=[("Brood", 2)],
            totaal=Decimal("1"),
        )
        data = OpenOrderStandSerializer(stand).data
        self.assertIsNone(data["opnieuw_url"])
        self.assertEqual(data["regels"], [{"naam": "Brood", "aantal": 2}])

    def test_open_order_wel_opnieuw_url(self) -> None:
        order = self._order()
        stand = OpenOrderStand(
            toestand=OPEN, order=order, checkout_url=None, regels=[], totaal=Decimal("1")
        )
        self.assertTrue(OpenOrderStandSerializer(stand).data["opnieuw_url"])
        self.assertFalse(OpenOrderStandSerializer(stand).data["datum_voorbij"])

    def test_datum_voorbij_geen_opnieuw_url(self) -> None:
        stand = OpenOrderStand(
            toestand=OPEN,
            order=self._order(),
            checkout_url=None,
            regels=[],
            totaal=Decimal("1"),
            datum_voorbij=True,
        )
        data = OpenOrderStandSerializer(stand).data
        self.assertTrue(data["datum_voorbij"])
        self.assertIsNone(data["opnieuw_url"])


class OpenOrderRegelSerializerTests(_Opzet):
    def test_naam_en_aantal(self) -> None:
        data = OpenOrderRegelSerializer({"naam": "Rode linzen 1 kg", "aantal": 3}).data
        self.assertEqual(dict(data), {"naam": "Rode linzen 1 kg", "aantal": 3})
