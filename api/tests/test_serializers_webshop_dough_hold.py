"""Serializer-tests voor het deeg-hold-endpoint: de buitendeur uit ADR-0002.

Het endpoint is publiek, dus dit is de plek waar rommel wordt tegengehouden
voordat de service ermee gaat rekenen.
"""

from __future__ import annotations

from api.serializers.webshop_dough_hold import (
    MAX_CART_ITEMS,
    DoughHoldItemSerializer,
    DoughHoldRequestSerializer,
)
from core.test_base import MadeFlowTestCase


class DoughHoldItemSerializerTests(MadeFlowTestCase):
    """Een mandje-regel: welk product en hoeveel."""

    def test_geldige_regel(self) -> None:
        serializer = DoughHoldItemSerializer(data={"product_id": 7, "quantity": 3})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_nul_stuks_wordt_geweigerd(self) -> None:
        """Nul hoort niet in een mandje; vasthouden van niets is geen claim."""
        serializer = DoughHoldItemSerializer(data={"product_id": 7, "quantity": 0})
        self.assertFalse(serializer.is_valid())

    def test_negatief_aantal_wordt_geweigerd(self) -> None:
        serializer = DoughHoldItemSerializer(data={"product_id": 7, "quantity": -2})
        self.assertFalse(serializer.is_valid())

    def test_absurd_aantal_wordt_geweigerd(self) -> None:
        serializer = DoughHoldItemSerializer(data={"product_id": 7, "quantity": 100000})
        self.assertFalse(serializer.is_valid())

    def test_product_is_verplicht(self) -> None:
        serializer = DoughHoldItemSerializer(data={"quantity": 3})
        self.assertFalse(serializer.is_valid())


class DoughHoldRequestSerializerTests(MadeFlowTestCase):
    """De hele aanvraag: een afhaaldatum plus het mandje."""

    def test_geldige_aanvraag(self) -> None:
        serializer = DoughHoldRequestSerializer(
            data={"date": "2026-04-15", "items": [{"product_id": 7, "quantity": 3}]}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_leeg_mandje_mag(self) -> None:
        """De klant die zijn mandje leegmaakt stuurt een lege lijst; dat is geldig."""
        serializer = DoughHoldRequestSerializer(data={"date": "2026-04-15", "items": []})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_datum_is_verplicht(self) -> None:
        serializer = DoughHoldRequestSerializer(data={"items": []})
        self.assertFalse(serializer.is_valid())

    def test_te_lange_lijst_wordt_geweigerd(self) -> None:
        """Een publiek endpoint hoeft geen mandje van duizenden regels te verwerken."""
        items = [{"product_id": i + 1, "quantity": 1} for i in range(MAX_CART_ITEMS + 1)]
        serializer = DoughHoldRequestSerializer(data={"date": "2026-04-15", "items": items})
        self.assertFalse(serializer.is_valid())
