"""Tests voor de RegelKloptSerializer (pakbon-intake hardening C6)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from sourcing.serializers import RegelKloptSerializer


class RegelKloptSerializerTests(MadeFlowTestCase):
    def test_minimaal_geldig(self) -> None:
        serializer = RegelKloptSerializer(data={"ingredient_id": 1})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertFalse(serializer.validated_data["is_organic"])
        self.assertIsNone(serializer.validated_data["inhoud_per_stuk"])

    def test_rejects_zonder_ingredient(self) -> None:
        serializer = RegelKloptSerializer(data={"is_organic": True})

        self.assertFalse(serializer.is_valid())

    def test_rejects_negatieve_inhoud(self) -> None:
        serializer = RegelKloptSerializer(data={"ingredient_id": 1, "inhoud_per_stuk": "0"})

        self.assertFalse(serializer.is_valid())
