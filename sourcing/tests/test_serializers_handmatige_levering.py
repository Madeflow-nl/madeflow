"""Tests voor de buitendeur van het met de hand invoeren van een levering."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.serializers import HandmatigeLeveringSerializer, HandmatigeRegelSerializer


class HandmatigeLeveringSerializerTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        self.vandaag = self.FIXED_NOW.date()

    def _payload(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "supplier_naam": "Landgoud",
            "leveringsdatum": self.vandaag.isoformat(),
            "regels": [
                {
                    "ingredient_id": self.ingredient.pk,
                    "hoeveelheid": "4",
                    "eenheid": "zak",
                    "inhoud_per_stuk": "25",
                    "inhoud_eenheid": "kg",
                }
            ],
        }
        data.update(overrides)
        return data

    def test_geldige_invoer(self) -> None:
        serializer = HandmatigeLeveringSerializer(data=self._payload())

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_zonder_leverancier_geen_levering(self) -> None:
        data = self._payload()
        data.pop("supplier_naam")

        serializer = HandmatigeLeveringSerializer(data=data)

        self.assertFalse(serializer.is_valid())
        self.assertIn("supplier_id", serializer.errors)

    def test_id_en_naam_tegelijk_is_dubbelop(self) -> None:
        serializer = HandmatigeLeveringSerializer(data=self._payload(supplier_id=1))

        self.assertFalse(serializer.is_valid())
        self.assertIn("supplier_naam", serializer.errors)

    def test_datum_in_de_toekomst_wordt_geweigerd(self) -> None:
        """Je legt vast wat binnenkwam, niet wat nog moet komen."""
        morgen = (self.vandaag + timedelta(days=1)).isoformat()

        serializer = HandmatigeLeveringSerializer(data=self._payload(leveringsdatum=morgen))

        self.assertFalse(serializer.is_valid())
        self.assertIn("leveringsdatum", serializer.errors)

    def test_datum_in_het_verleden_mag(self) -> None:
        """Terugwerkend invoeren is juist de bedoeling."""
        vorige_week = (self.vandaag - timedelta(days=7)).isoformat()

        serializer = HandmatigeLeveringSerializer(data=self._payload(leveringsdatum=vorige_week))

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_zonder_regels_geen_levering(self) -> None:
        serializer = HandmatigeLeveringSerializer(data=self._payload(regels=[]))

        self.assertFalse(serializer.is_valid())
        self.assertIn("regels", serializer.errors)

    def test_hoeveelheid_nul_wordt_geweigerd(self) -> None:
        regels = [
            {
                "ingredient_id": self.ingredient.pk,
                "hoeveelheid": "0",
                "eenheid": "zak",
            }
        ]

        serializer = HandmatigeLeveringSerializer(data=self._payload(regels=regels))

        self.assertFalse(serializer.is_valid())

    def test_gewichtseenheid_zonder_getal_wordt_geweigerd(self) -> None:
        """Zelfde cross-field regel als op het pakbon-controle-scherm."""
        regels = [
            {
                "ingredient_id": self.ingredient.pk,
                "hoeveelheid": "4",
                "eenheid": "zak",
                "inhoud_eenheid": "kg",
            }
        ]

        serializer = HandmatigeLeveringSerializer(data=self._payload(regels=regels))

        self.assertFalse(serializer.is_valid())

    def test_zonder_inhoud_is_geldig(self) -> None:
        """Alleen tellen wat er binnenkwam mag; netto blijft dan leeg."""
        regels = [
            {
                "ingredient_id": self.ingredient.pk,
                "hoeveelheid": "20",
                "eenheid": "kg",
            }
        ]

        serializer = HandmatigeLeveringSerializer(data=self._payload(regels=regels))

        self.assertTrue(serializer.is_valid(), serializer.errors)


class HandmatigeRegelSerializerTests(MadeFlowTestCase):
    """De regel-buitendeur los, zonder de omhullende levering."""

    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")

    def test_alleen_ingredient_en_hoeveelheid_volstaat(self) -> None:
        serializer = HandmatigeRegelSerializer(
            data={"ingredient_id": self.ingredient.pk, "hoeveelheid": "3"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["eenheid"], "")
        self.assertIsNone(serializer.validated_data["inhoud_per_stuk"])

    def test_kilo_zonder_inhoud_per_stuk_is_een_halve_staat(self) -> None:
        serializer = HandmatigeRegelSerializer(
            data={
                "ingredient_id": self.ingredient.pk,
                "hoeveelheid": "3",
                "inhoud_eenheid": "kg",
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("inhoud_per_stuk", serializer.errors)

    def test_stuks_zonder_getal_mag_wel(self) -> None:
        """Een niet-massa eenheid vraagt geen gewicht; netto blijft dan simpelweg leeg."""
        serializer = HandmatigeRegelSerializer(
            data={
                "ingredient_id": self.ingredient.pk,
                "hoeveelheid": "30",
                "inhoud_eenheid": "stuks",
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
