"""Tests for recipes DRF Serializers.

Per CLAUDE.md: valid + invalid per serializer, dedicated form/serializer tests.
"""

from __future__ import annotations

from django.test import TestCase

from recipes.serializers import (
    BasisdeegLinkSerializer,
    RecipeCategoryChangeSerializer,
    RecipeComponentInputSerializer,
    RecipeCreateSerializer,
    RecipeIngredientInputSerializer,
)


class RecipeIngredientInputSerializerTests(TestCase):
    """Tests for RecipeIngredientInputSerializer."""

    def test_valid_with_percentage(self) -> None:
        """Percentage coerced to Decimal."""
        from decimal import Decimal

        s = RecipeIngredientInputSerializer(
            data={
                "ingredient_name": "Tarwebloem",
                "percentage": "100",
                "input_mode": "pct",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["percentage"], Decimal("100"))
        self.assertIsNone(s.validated_data["amount_grams"])

    def test_valid_with_amount_grams(self) -> None:
        """amount_grams coerced to Decimal."""
        from decimal import Decimal

        s = RecipeIngredientInputSerializer(
            data={
                "ingredient_name": "Water",
                "amount_grams": "325.50",
                "input_mode": "gram",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["amount_grams"], Decimal("325.50"))

    def test_blank_percentage_coerced_to_none(self) -> None:
        """Empty string percentage becomes None."""
        s = RecipeIngredientInputSerializer(
            data={
                "ingredient_name": "Zout",
                "percentage": "",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIsNone(s.validated_data["percentage"])

    def test_invalid_percentage_not_numeric(self) -> None:
        """Non-numeric percentage fails."""
        s = RecipeIngredientInputSerializer(
            data={
                "ingredient_name": "Bloem",
                "percentage": "abc",
            }
        )
        self.assertFalse(s.is_valid())
        self.assertIn("percentage", s.errors)

    def test_invalid_amount_grams_not_numeric(self) -> None:
        """Non-numeric amount_grams fails."""
        s = RecipeIngredientInputSerializer(
            data={
                "ingredient_name": "Bloem",
                "amount_grams": "veel",
            }
        )
        self.assertFalse(s.is_valid())
        self.assertIn("amount_grams", s.errors)


class RecipeComponentInputSerializerTests(TestCase):
    """Tests for RecipeComponentInputSerializer."""

    def test_valid_existing_recipe_ref(self) -> None:
        """Valid component with percentage coerced to Decimal."""
        from decimal import Decimal

        s = RecipeComponentInputSerializer(
            data={
                "child_recipe_id": 1,
                "role": "voorbereiding",
                "percentage": "30",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["percentage"], Decimal("30"))

    def test_valid_with_amount_grams(self) -> None:
        """amount_grams coerced to Decimal."""
        from decimal import Decimal

        s = RecipeComponentInputSerializer(
            data={
                "child_recipe_id": 2,
                "amount_grams": "200.00",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["amount_grams"], Decimal("200.00"))

    def test_blank_amount_grams_coerced_to_none(self) -> None:
        """Empty string amount_grams becomes None."""
        s = RecipeComponentInputSerializer(
            data={
                "child_recipe_id": 1,
                "amount_grams": "",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIsNone(s.validated_data["amount_grams"])

    def test_invalid_percentage_not_numeric(self) -> None:
        """Non-numeric percentage fails."""
        s = RecipeComponentInputSerializer(
            data={
                "child_recipe_id": 1,
                "percentage": "nee",
            }
        )
        self.assertFalse(s.is_valid())
        self.assertIn("percentage", s.errors)


class RecipeCreateSerializerTests(TestCase):
    """Tests for RecipeCreateSerializer."""

    def test_valid_simple_recipe(self) -> None:
        """Valid simple recipe with ingredients."""
        data = {
            "name": "Focaccia",
            "ingredients": [
                {"ingredient_name": "Tarwebloem", "percentage": "100"},
                {"ingredient_name": "Water", "percentage": "65"},
            ],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Focaccia")

    def test_valid_with_components(self) -> None:
        """Valid composed recipe with components."""
        data = {
            "name": "Liberte",
            "components": [
                {"child_recipe_id": 1, "role": "voorbereiding"},
            ],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)

    def test_invalid_empty_name(self) -> None:
        """Empty name should fail."""
        data = {
            "name": "   ",
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_invalid_name_too_long(self) -> None:
        """Name > 200 chars should fail."""
        data = {
            "name": "A" * 201,
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_invalid_no_ingredients_or_components(self) -> None:
        """Neither ingredients nor components should fail."""
        data = {"name": "Leeg Recept"}
        s = RecipeCreateSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_stuksgewicht_is_geen_invoer_meer(self) -> None:
        """R16e: een stuksgewicht bij aanmaken is een onbekend veld (gesloten lijst), ook leeg."""
        for waarde in ("300", None):
            data = {
                "name": "Test",
                "final_weight": waarde,
                "ingredients": [{"ingredient_name": "Bloem", "percentage": "100"}],
            }
            s = RecipeCreateSerializer(data=data)
            self.assertFalse(s.is_valid())
            self.assertIn("herlaad", str(s.errors))

    def test_notes_max_length(self) -> None:
        """Notes > 2000 chars should fail."""
        data = {
            "name": "Test",
            "notes": "x" * 2001,
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertFalse(s.is_valid())

    def test_name_stripped(self) -> None:
        """Name should be stripped of whitespace."""
        data = {
            "name": "  Croissant  ",
            "ingredients": [{"ingredient_name": "Bloem"}],
        }
        s = RecipeCreateSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Croissant")


class RecipeCategoryChangeSerializerTests(TestCase):
    """Tests for RecipeCategoryChangeSerializer."""

    def test_valid_set_category(self) -> None:
        """Set category_id."""
        s = RecipeCategoryChangeSerializer(data={"category_id": 3})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["category_id"], 3)

    def test_valid_remove_category(self) -> None:
        """category_id=null removes category."""
        s = RecipeCategoryChangeSerializer(data={"category_id": None})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIsNone(s.validated_data["category_id"])

    def test_valid_empty_body(self) -> None:
        """Empty body is valid (no required fields)."""
        s = RecipeCategoryChangeSerializer(data={})
        self.assertTrue(s.is_valid(), s.errors)

    def test_invalid_non_integer_category_id(self) -> None:
        """Non-integer category_id should fail."""
        s = RecipeCategoryChangeSerializer(data={"category_id": "abc"})
        self.assertFalse(s.is_valid())


class RecipeEenhedenSerializerTests(TestCase):
    """POST .../eenheden/: alleen g of kg, voor het recept en per regel (productowner 6 dec 2026)."""

    def test_geldig_en_ongeldig(self) -> None:
        from recipes.serializers import RecipeEenhedenSerializer

        goed = RecipeEenhedenSerializer(data={"standaard": "kg", "regels": {"Zout": "g"}})
        self.assertTrue(goed.is_valid(), goed.errors)
        self.assertEqual(goed.validated_data["regels"], {"Zout": "g"})
        leeg = RecipeEenhedenSerializer(data={"standaard": ""})
        self.assertTrue(leeg.is_valid(), leeg.errors)
        self.assertEqual(leeg.validated_data["regels"], {})
        self.assertFalse(RecipeEenhedenSerializer(data={"standaard": "l"}).is_valid())
        self.assertFalse(
            RecipeEenhedenSerializer(data={"standaard": "g", "regels": {"Zout": "ml"}}).is_valid()
        )


class BasisdeegLinkSerializerTests(TestCase):
    """Tests for BasisdeegLinkSerializer."""

    def test_valid_default_rest_gewicht(self) -> None:
        """Alleen source_recipe_id -> default-modus rest_gewicht, percentage None."""
        s = BasisdeegLinkSerializer(data={"source_recipe_id": 5})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["mode"], BasisdeegLinkSerializer.MODE_REST)
        self.assertIsNone(s.validated_data["percentage"])

    def test_valid_percentage_mode(self) -> None:
        """Percentage-modus met percentage is geldig."""
        from decimal import Decimal

        s = BasisdeegLinkSerializer(
            data={"source_recipe_id": 5, "mode": "percentage", "percentage": "90"}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["percentage"], Decimal("90"))

    def test_invalid_missing_source(self) -> None:
        """source_recipe_id is verplicht."""
        s = BasisdeegLinkSerializer(data={})
        self.assertFalse(s.is_valid())
        self.assertIn("source_recipe_id", s.errors)

    def test_invalid_percentage_mode_without_percentage(self) -> None:
        """Percentage-modus zonder percentage-waarde faalt (cross-field)."""
        s = BasisdeegLinkSerializer(data={"source_recipe_id": 5, "mode": "percentage"})
        self.assertFalse(s.is_valid())
        self.assertIn("percentage", s.errors)

    def test_invalid_unknown_mode(self) -> None:
        """Onbekende modus faalt."""
        s = BasisdeegLinkSerializer(data={"source_recipe_id": 5, "mode": "onzin"})
        self.assertFalse(s.is_valid())
