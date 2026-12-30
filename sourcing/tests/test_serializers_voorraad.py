"""Tests voor de VoorraadtellingSerializer (sourcing C8b-2)."""

from __future__ import annotations

from datetime import date

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from sourcing.serializers import (
    VoorraadtellingBulkRegelSerializer,
    VoorraadtellingenBulkSerializer,
    VoorraadtellingSerializer,
)


class VoorraadtellingSerializerTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_accepts_kg(self) -> None:
        serializer = VoorraadtellingSerializer(
            data={"ingredient_id": 1, "hoeveelheid": "25", "eenheid": "kg"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_eenheid_default_kg(self) -> None:
        """Zonder eenheid valt de telling terug op kg (bakker telt meestal in kg)."""
        serializer = VoorraadtellingSerializer(data={"ingredient_id": 1, "hoeveelheid": "25"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["eenheid"], "kg")

    def test_teldatum_default_vandaag(self) -> None:
        serializer = VoorraadtellingSerializer(data={"ingredient_id": 1, "hoeveelheid": "25"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["teldatum"], date(2026, 5, 6))

    def test_accepts_expliciete_teldatum(self) -> None:
        serializer = VoorraadtellingSerializer(
            data={"ingredient_id": 1, "hoeveelheid": "25", "teldatum": "2026-05-01"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["teldatum"], date(2026, 5, 1))

    def test_rejects_toekomstige_teldatum(self) -> None:
        serializer = VoorraadtellingSerializer(
            data={"ingredient_id": 1, "hoeveelheid": "25", "teldatum": "2026-05-07"}
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("teldatum", serializer.errors)

    def test_rejects_niet_massa_eenheid(self) -> None:
        """Een niet-massa-eenheid kan geen voorraad-ijkpunt zijn -> nette 400 op eenheid."""
        serializer = VoorraadtellingSerializer(
            data={"ingredient_id": 1, "hoeveelheid": "10", "eenheid": "stuks"}
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("eenheid", serializer.errors)

    def test_rejects_missing_hoeveelheid(self) -> None:
        serializer = VoorraadtellingSerializer(data={"ingredient_id": 1})

        self.assertFalse(serializer.is_valid())
        self.assertIn("hoeveelheid", serializer.errors)

    def test_rejects_zero(self) -> None:
        serializer = VoorraadtellingSerializer(data={"ingredient_id": 1, "hoeveelheid": "0"})

        self.assertFalse(serializer.is_valid())

    def test_reden_is_optioneel(self) -> None:
        """De toelichting is vrijwillig - leeg mag."""
        serializer = VoorraadtellingSerializer(
            data={"ingredient_id": 1, "hoeveelheid": "25", "reden": ""}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)


class VoorraadtellingenBulkSerializerTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_bulk_regel_serializer_accepts_kg(self) -> None:
        serializer = VoorraadtellingBulkRegelSerializer(
            data={"ingredient_id": 1, "hoeveelheid": "25", "eenheid": "kg"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_accepts_meerdere_regels_met_een_teldatum(self) -> None:
        serializer = VoorraadtellingenBulkSerializer(
            data={
                "teldatum": "2026-05-01",
                "regels": [
                    {"ingredient_id": 1, "hoeveelheid": "25", "eenheid": "kg"},
                    {"ingredient_id": 2, "hoeveelheid": "1500", "eenheid": "g"},
                ],
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["teldatum"], date(2026, 5, 1))
        self.assertEqual(len(serializer.validated_data["regels"]), 2)

    def test_rejects_lege_regels(self) -> None:
        serializer = VoorraadtellingenBulkSerializer(data={"teldatum": "2026-05-01", "regels": []})

        self.assertFalse(serializer.is_valid())
        self.assertIn("regels", serializer.errors)

    def test_rejects_toekomstige_teldatum(self) -> None:
        serializer = VoorraadtellingenBulkSerializer(
            data={
                "teldatum": "2026-05-07",
                "regels": [{"ingredient_id": 1, "hoeveelheid": "25", "eenheid": "kg"}],
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("teldatum", serializer.errors)

    def test_rejects_niet_massa_eenheid(self) -> None:
        serializer = VoorraadtellingenBulkSerializer(
            data={
                "teldatum": "2026-05-01",
                "regels": [{"ingredient_id": 1, "hoeveelheid": "10", "eenheid": "stuks"}],
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("regels", serializer.errors)
