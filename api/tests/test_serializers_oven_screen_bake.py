"""Invoercontract voor een afgeronde bak van de ovenwekker (ADR-0017)."""

from __future__ import annotations

from typing import Any

from django.test import SimpleTestCase

from api.serializers.oven_screen_bake import OvenScreenBakeSerializer
from production.services.gemelde_bak import MAX_AANTAL


def _bak(**extra: Any) -> dict[str, Any]:
    return {
        "product_id": 7,
        "quantity": 18,
        "completed_at": "2026-08-26T09:50:00Z",
        "bake_id": "bak-0001-abcdef",
        **extra,
    }


class OvenScreenBakeSerializerTests(SimpleTestCase):
    def test_geldige_bak(self) -> None:
        serializer = OvenScreenBakeSerializer(data=_bak())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["quantity"], 18)
        self.assertIsNotNone(serializer.validated_data["completed_at"].tzinfo)

    def test_onbekend_en_ontbrekend_veld_worden_geweigerd(self) -> None:
        self.assertFalse(OvenScreenBakeSerializer(data=_bak(name="Proefbrood")).is_valid())
        for veld in ("product_id", "quantity", "completed_at", "bake_id"):
            with self.subTest(veld=veld):
                data = _bak()
                del data[veld]
                self.assertFalse(OvenScreenBakeSerializer(data=data).is_valid())

    def test_ongeldige_waarden_worden_geweigerd(self) -> None:
        for fout in (
            {"product_id": 0},
            {"product_id": "x"},
            {"quantity": 0},
            {"quantity": MAX_AANTAL + 1},
            {"completed_at": "2026-08-26 09:50"},
            {"completed_at": "2026-08-26T11:50:00+02:00"},
            {"bake_id": "kort"},
            {"bake_id": "met spatie erin"},
            {"bake_id": "x" * 65},
        ):
            with self.subTest(fout=fout):
                self.assertFalse(OvenScreenBakeSerializer(data=_bak(**fout)).is_valid())
