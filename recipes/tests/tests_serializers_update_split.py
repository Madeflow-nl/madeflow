"""Tests for wizard/sheet update-split serializers.

RecipeStructureUpdateSerializer en RecipeProductionUpdateSerializer horen bij
het COMMIT_0 wizard/sheet split werk. Apart bestand om tests_serializers.py
onder het 400-regel budget te houden.
"""

from __future__ import annotations

from django.test import TestCase

from recipes.serializers import (
    RecipeCreateSerializer,
    RecipeProductionUpdateSerializer,
    RecipeStructureUpdateSerializer,
)


class RecipeStructureUpdateSerializerTests(TestCase):
    """Tests for RecipeStructureUpdateSerializer (wizard pad)."""

    def test_valid_with_ingredients(self) -> None:
        """Name + ingredients passes validation."""
        data = {
            "name": "Liberte",
            "ingredients": [{"ingredient_name": "Tarwebloem", "percentage": "100"}],
            "loaded_updated_at": "2026-01-01T00:00:00Z",
        }
        s = RecipeStructureUpdateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Liberte")

    def test_valid_with_components(self) -> None:
        """Name + components passes validation."""
        data = {
            "name": "Liberte",
            "components": [{"child_recipe_id": 1, "role": "voorbereiding"}],
            "loaded_updated_at": "2026-01-01T00:00:00Z",
        }
        s = RecipeStructureUpdateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)

    def test_invalid_empty_name(self) -> None:
        """Empty name fails."""
        data = {
            "name": "",
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeStructureUpdateSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_invalid_no_ingredients_no_components(self) -> None:
        """Cross-field: neither ingredients nor components fails."""
        data = {"name": "Leeg"}
        s = RecipeStructureUpdateSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_name_stripped(self) -> None:
        """Name whitespace stripped."""
        data = {
            "name": "  Croissant  ",
            "ingredients": [{"ingredient_name": "Bloem"}],
            "loaded_updated_at": "2026-01-01T00:00:00Z",
        }
        s = RecipeStructureUpdateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Croissant")


class RecipeProductionUpdateSerializerTests(TestCase):
    """Tests for RecipeProductionUpdateSerializer (sheet pad)."""

    def test_valid_default_quantity_only(self) -> None:
        """Only default_quantity is a valid minimal payload."""
        s = RecipeProductionUpdateSerializer(data={"default_quantity": 10})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["default_quantity"], 10)

    def test_valid_multiple_fields(self) -> None:
        """default_quantity + batch_g + loss values is valid (R16e: batch, geen stuksgewicht)."""
        from decimal import Decimal

        data = {
            "default_quantity": 50,
            "batch_g": "780",
            "production_loss": "5.0",
            "bake_loss": "10.0",
        }
        s = RecipeProductionUpdateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["default_quantity"], 50)
        self.assertEqual(s.validated_data["batch_g"], Decimal("780"))
        self.assertEqual(s.validated_data["production_loss"], Decimal("5.0"))
        self.assertEqual(s.validated_data["bake_loss"], Decimal("10.0"))

    def test_invalid_default_quantity_zero(self) -> None:
        """default_quantity=0 fails (min_value=1)."""
        s = RecipeProductionUpdateSerializer(data={"default_quantity": 0})
        self.assertFalse(s.is_valid())

    def test_invalid_default_quantity_negative(self) -> None:
        """Negative default_quantity fails."""
        s = RecipeProductionUpdateSerializer(data={"default_quantity": -5})
        self.assertFalse(s.is_valid())

    def test_invalid_empty_payload(self) -> None:
        """Cross-field: empty payload (no production field) fails."""
        s = RecipeProductionUpdateSerializer(data={})
        self.assertFalse(s.is_valid())

    def test_invalid_non_numeric_final_weight(self) -> None:
        """Non-numeric final_weight fails."""
        s = RecipeProductionUpdateSerializer(data={"final_weight": "abc"})
        self.assertFalse(s.is_valid())

    def test_voorraad_only_payload_is_valid(self) -> None:
        """Een voorraad-only save (geen productie-veld) is geldig."""
        s = RecipeProductionUpdateSerializer(data={"houd_voorraad": True, "uitgang": "verkoop"})
        self.assertTrue(s.is_valid(), s.errors)

    def test_uitgang_verbruik_leidt_eenheid_gram_af(self) -> None:
        """De eenheid wordt server-side afgeleid uit uitgang (invariant)."""
        s = RecipeProductionUpdateSerializer(data={"uitgang": "verbruik"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["voorraad_eenheid"], "gram")

    def test_uitgang_verkoop_leidt_eenheid_stuks_af(self) -> None:
        s = RecipeProductionUpdateSerializer(data={"uitgang": "verkoop"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["voorraad_eenheid"], "stuks")

    def test_invalid_uitgang_geweigerd(self) -> None:
        s = RecipeProductionUpdateSerializer(data={"uitgang": "onzin"})
        self.assertFalse(s.is_valid())

    def test_lege_uitgang_geweigerd_geen_corrupte_enum(self) -> None:
        """Blank uitgang mag geen ongeldige enum-waarde persisteren (voordeur)."""
        s = RecipeProductionUpdateSerializer(data={"uitgang": ""})
        self.assertFalse(s.is_valid())


class RecipeCreateSerializerDefaultQuantityTests(TestCase):
    """Tests for default_quantity field on RecipeCreateSerializer."""

    def test_default_is_one(self) -> None:
        """default_quantity defaults to 1 when omitted."""
        data = {
            "name": "Croissant",
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["default_quantity"], 1)

    def test_valid_custom_value(self) -> None:
        """Explicit default_quantity accepted."""
        data = {
            "name": "Croissant",
            "default_quantity": 24,
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["default_quantity"], 24)

    def test_invalid_default_quantity_zero(self) -> None:
        """default_quantity=0 fails (min_value=1)."""
        data = {
            "name": "Croissant",
            "default_quantity": 0,
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertFalse(s.is_valid())
