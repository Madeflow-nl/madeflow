"""Serializers van de nieuw-ingrediënt-modal."""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.serializers import (
    IngredientCreateSerializer,
    IngredientUpdateSerializer,
    IngredientVoorstelQuerySerializer,
)


class IngredientVoorstelQuerySerializerTests(SimpleTestCase):
    def test_naam_is_optioneel_en_standaard_leeg(self) -> None:
        serializer = IngredientVoorstelQuerySerializer(data={})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["name"], "")

    def test_te_lange_naam_wordt_geweigerd(self) -> None:
        serializer = IngredientVoorstelQuerySerializer(data={"name": "x" * 201})
        self.assertFalse(serializer.is_valid())


class IngredientCreateModalVeldenTests(SimpleTestCase):
    def test_modal_velden_hebben_veilige_standaarden(self) -> None:
        serializer = IngredientCreateSerializer(data={"name": "Tonkabonen"})
        self.assertTrue(serializer.is_valid())
        data = serializer.validated_data
        self.assertFalse(data["allergen_free"])
        self.assertFalse(data["categorie_gekozen"])
        self.assertTrue(data["auto_allergenen"])
        self.assertTrue(data["auto_voeding"])
        self.assertNotIn("allergens_bevestigd", data)

    def test_update_accepteert_allergens_bevestigd(self) -> None:
        serializer = IngredientUpdateSerializer(data={"allergens_bevestigd": True})
        self.assertTrue(serializer.is_valid())
        self.assertTrue(serializer.validated_data["allergens_bevestigd"])
