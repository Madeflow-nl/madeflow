"""Tests for ingredient and category DRF Serializers.

Per CLAUDE.md: valid + invalid per serializer, dedicated form/serializer tests.
Split from tests_serializers.py for file-size budget.
"""

from __future__ import annotations

from django.test import TestCase

from recipes.serializers import (
    CategoryCreateSerializer,
    CategoryUpdateSerializer,
    IngredientCreateSerializer,
    IngredientUpdateSerializer,
    MarkAllergenFreeSerializer,
)


class MarkAllergenFreeSerializerTests(TestCase):
    """Tests for MarkAllergenFreeSerializer."""

    def test_valid_ids(self) -> None:
        s = MarkAllergenFreeSerializer(data={"ingredient_ids": [1, 2, 3]})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["ingredient_ids"], [1, 2, 3])

    def test_empty_list_rejected(self) -> None:
        s = MarkAllergenFreeSerializer(data={"ingredient_ids": []})
        self.assertFalse(s.is_valid())

    def test_missing_field_rejected(self) -> None:
        s = MarkAllergenFreeSerializer(data={})
        self.assertFalse(s.is_valid())


class IngredientCreateSerializerTests(TestCase):
    """Tests for IngredientCreateSerializer."""

    def test_valid_minimal(self) -> None:
        """Minimal valid: just a name."""
        s = IngredientCreateSerializer(data={"name": "Tarwebloem"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Tarwebloem")

    def test_valid_with_allergens(self) -> None:
        """Valid with allergens list."""
        s = IngredientCreateSerializer(data={"name": "Bloem", "allergens": ["gluten"]})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["allergens"], ["gluten"])

    def test_valid_with_cost_and_nutrition(self) -> None:
        """cost_per_kg and nutrition coerced to Decimal."""
        from decimal import Decimal

        s = IngredientCreateSerializer(
            data={
                "name": "Boter",
                "cost_per_kg": "4.50",
                "energy_kj": "3054",
                "fat": "81.0",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["cost_per_kg"], Decimal("4.50"))
        self.assertEqual(s.validated_data["energy_kj"], Decimal("3054"))
        self.assertEqual(s.validated_data["fat"], Decimal("81.0"))

    def test_invalid_empty_name(self) -> None:
        """Empty name should fail."""
        s = IngredientCreateSerializer(data={"name": "  "})
        self.assertFalse(s.is_valid())

    def test_invalid_name_too_long(self) -> None:
        """Name > 200 chars should fail."""
        s = IngredientCreateSerializer(data={"name": "X" * 201})
        self.assertFalse(s.is_valid())

    def test_invalid_cost_per_kg_not_a_number(self) -> None:
        """Non-numeric cost_per_kg should fail."""
        s = IngredientCreateSerializer(data={"name": "Bloem", "cost_per_kg": "abc"})
        self.assertFalse(s.is_valid())
        self.assertIn("cost_per_kg", s.errors)

    def test_invalid_nutrition_not_a_number(self) -> None:
        """Non-numeric nutrition field should fail."""
        s = IngredientCreateSerializer(data={"name": "Bloem", "energy_kj": "veel"})
        self.assertFalse(s.is_valid())
        self.assertIn("energy_kj", s.errors)

    def test_invalid_allergen_code(self) -> None:
        """Unknown allergen code should fail."""
        s = IngredientCreateSerializer(data={"name": "Bloem", "allergens": ["onzin"]})
        self.assertFalse(s.is_valid())
        self.assertIn("allergens", s.errors)

    def test_name_stripped(self) -> None:
        """Name should be stripped."""
        s = IngredientCreateSerializer(data={"name": "  Roggemeel  "})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Roggemeel")


class IngredientUpdateSerializerTests(TestCase):
    """Tests for IngredientUpdateSerializer."""

    def test_valid_partial_update(self) -> None:
        """Only category field."""
        s = IngredientUpdateSerializer(data={"category": "bloem"})
        self.assertTrue(s.is_valid(), s.errors)

    def test_valid_with_nutrition_coerced(self) -> None:
        """Nutrition fields coerced to Decimal."""
        from decimal import Decimal

        s = IngredientUpdateSerializer(data={"energy_kj": "1400", "fat": "1.2"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["energy_kj"], Decimal("1400"))
        self.assertEqual(s.validated_data["fat"], Decimal("1.2"))

    def test_invalid_empty_name(self) -> None:
        """Empty name when provided should fail."""
        s = IngredientUpdateSerializer(data={"name": ""})
        self.assertFalse(s.is_valid())

    def test_invalid_category(self) -> None:
        """Unknown category should fail."""
        s = IngredientUpdateSerializer(data={"category": "onzin"})
        self.assertFalse(s.is_valid())
        self.assertIn("category", s.errors)

    def test_invalid_unit(self) -> None:
        """Unknown unit should fail."""
        s = IngredientUpdateSerializer(data={"unit": "bushels"})
        self.assertFalse(s.is_valid())
        self.assertIn("unit", s.errors)

    def test_invalid_cost_per_kg_not_a_number(self) -> None:
        """Non-numeric cost_per_kg should fail."""
        s = IngredientUpdateSerializer(data={"cost_per_kg": "abc"})
        self.assertFalse(s.is_valid())
        self.assertIn("cost_per_kg", s.errors)

    def test_invalid_nutrition_not_a_number(self) -> None:
        """Non-numeric nutrition should fail."""
        s = IngredientUpdateSerializer(data={"fat": "veel"})
        self.assertFalse(s.is_valid())
        self.assertIn("fat", s.errors)

    def test_invalid_allergen_code(self) -> None:
        """Unknown allergen code should fail."""
        s = IngredientUpdateSerializer(data={"allergens": ["nep"]})
        self.assertFalse(s.is_valid())
        self.assertIn("allergens", s.errors)


class CategoryCreateSerializerTests(TestCase):
    """Tests for CategoryCreateSerializer."""

    def test_valid_minimal(self) -> None:
        """Minimal: just name."""
        s = CategoryCreateSerializer(data={"name": "Brood"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["name"], "Brood")
        self.assertEqual(s.validated_data["color"], "#9a8d7e")

    def test_valid_full(self) -> None:
        """All fields."""
        s = CategoryCreateSerializer(data={"name": "Gebak", "color": "#ff0000", "display_order": 2})
        self.assertTrue(s.is_valid(), s.errors)

    def test_invalid_empty_name(self) -> None:
        """Empty name should fail."""
        s = CategoryCreateSerializer(data={"name": "  "})
        self.assertFalse(s.is_valid())

    def test_invalid_name_too_long(self) -> None:
        """Name > 50 chars should fail."""
        s = CategoryCreateSerializer(data={"name": "A" * 51})
        self.assertFalse(s.is_valid())


class CategoryUpdateSerializerTests(TestCase):
    """Tests for CategoryUpdateSerializer."""

    def test_valid_partial(self) -> None:
        """Only color."""
        s = CategoryUpdateSerializer(data={"color": "#3498db"})
        self.assertTrue(s.is_valid(), s.errors)

    def test_invalid_empty_name(self) -> None:
        """Empty name when provided should fail."""
        s = CategoryUpdateSerializer(data={"name": ""})
        self.assertFalse(s.is_valid())
