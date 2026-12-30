"""Tests voor de NieuwIngredientSerializer (pakbon-intake hardening C5)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from sourcing.serializers import NieuwIngredientSerializer


class NieuwIngredientSerializerTests(MadeFlowTestCase):
    def test_minimaal_geldig(self) -> None:
        serializer = NieuwIngredientSerializer(data={"naam": "Eieren"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["naam"], "Eieren")
        self.assertFalse(serializer.validated_data["is_organic"])
        self.assertIsNone(serializer.validated_data["gewicht_per_stuk_g"])

    def test_rejects_lege_naam(self) -> None:
        serializer = NieuwIngredientSerializer(data={"naam": "   "})

        self.assertFalse(serializer.is_valid())

    def test_rejects_negatief_gewicht(self) -> None:
        serializer = NieuwIngredientSerializer(data={"naam": "Eieren", "gewicht_per_stuk_g": "0"})

        self.assertFalse(serializer.is_valid())
