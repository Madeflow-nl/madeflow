"""Tests voor SaveHeldCartSerializer (buitendeur van 'tafel opslaan').

Shape-validatie: geldig label + regels, en de weigeringen (leeg label, lege
regels, een regel die zowel productregel als vrije regel is = XOR-schending).
"""

from __future__ import annotations

from typing import Any

from core.test_base import MadeFlowTestCase
from kassa.serializers import HeldCartIdSerializer, SaveHeldCartSerializer


class SaveHeldCartSerializerTests(MadeFlowTestCase):
    """De opslaan-payload moet een niet-leeg label en geldige regels hebben."""

    def _data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "label": "Tafel 3",
            "lines": [{"productId": 1, "productName": "Volkoren", "qty": 2, "unitPrice": 3.5}],
        }
        data.update(overrides)
        return data

    def test_geldige_payload(self) -> None:
        serializer = SaveHeldCartSerializer(data=self._data())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_vrije_regel_geldig(self) -> None:
        serializer = SaveHeldCartSerializer(
            data=self._data(
                lines=[{"isFree": True, "productName": "Vrij bedrag", "freeAmount": 3.5, "qty": 1}]
            )
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_leeg_label_invalid(self) -> None:
        serializer = SaveHeldCartSerializer(data=self._data(label=""))
        self.assertFalse(serializer.is_valid())
        self.assertIn("label", serializer.errors)

    def test_alleen_spaties_label_invalid(self) -> None:
        serializer = SaveHeldCartSerializer(data=self._data(label="   "))
        self.assertFalse(serializer.is_valid())
        self.assertIn("label", serializer.errors)

    def test_lege_lines_invalid(self) -> None:
        serializer = SaveHeldCartSerializer(data=self._data(lines=[]))
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_ontbrekende_lines_invalid(self) -> None:
        serializer = SaveHeldCartSerializer(data={"label": "Tafel 3"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_regel_product_en_vrij_tegelijk_invalid(self) -> None:
        """XOR: een regel mag niet tegelijk productregel (productId) en vrij (isFree) zijn."""
        serializer = SaveHeldCartSerializer(
            data=self._data(lines=[{"productId": 1, "isFree": True, "qty": 1}])
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_regel_noch_product_noch_vrij_invalid(self) -> None:
        """Een regel zonder productId en zonder isFree is structureel ongeldig."""
        serializer = SaveHeldCartSerializer(data=self._data(lines=[{"qty": 1}]))
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)


class HeldCartIdSerializerTests(MadeFlowTestCase):
    """De id-buitendeur voor weggooien/terugladen: een positief geheel getal."""

    def test_geldig_id(self) -> None:
        serializer = HeldCartIdSerializer(data={"held_cart_id": 7})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_ontbrekend_id_invalid(self) -> None:
        serializer = HeldCartIdSerializer(data={})
        self.assertFalse(serializer.is_valid())
        self.assertIn("held_cart_id", serializer.errors)

    def test_nul_id_invalid(self) -> None:
        serializer = HeldCartIdSerializer(data={"held_cart_id": 0})
        self.assertFalse(serializer.is_valid())
        self.assertIn("held_cart_id", serializer.errors)
