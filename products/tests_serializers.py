"""Tests voor product-app serializers."""

from __future__ import annotations

from django.test import SimpleTestCase

from products.serializers import (
    CategoryAllesReorderSerializer,
    CategoryUpdateSerializer,
    ProductReorderSerializer,
)


class ProductReorderSerializerTests(SimpleTestCase):
    """Valid + invalid input voor de reorder-serializer."""

    def test_valid_list_of_ints(self) -> None:
        """Een lijst ints is geldig en blijft als ints in validated_data."""
        serializer = ProductReorderSerializer(data={"ids": [3, 1, 2]})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["ids"], [3, 1, 2])

    def test_string_ints_coerced(self) -> None:
        """IntegerField coerced numerieke strings naar ints."""
        serializer = ProductReorderSerializer(data={"ids": ["3", "1"]})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["ids"], [3, 1])

    def test_empty_list_invalid(self) -> None:
        """Een lege lijst is ongeldig (allow_empty=False)."""
        serializer = ProductReorderSerializer(data={"ids": []})
        self.assertFalse(serializer.is_valid())
        self.assertIn("ids", serializer.errors)

    def test_missing_ids_invalid(self) -> None:
        """Ontbrekend ids-veld is ongeldig."""
        serializer = ProductReorderSerializer(data={})
        self.assertFalse(serializer.is_valid())
        self.assertIn("ids", serializer.errors)

    def test_not_a_list_invalid(self) -> None:
        """Een niet-lijst waarde voor ids is ongeldig."""
        serializer = ProductReorderSerializer(data={"ids": "nope"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("ids", serializer.errors)

    def test_non_int_child_invalid(self) -> None:
        """Een niet-numerieke child is ongeldig."""
        serializer = ProductReorderSerializer(data={"ids": ["a", "b"]})
        self.assertFalse(serializer.is_valid())
        self.assertIn("ids", serializer.errors)


class CategoryAllesReorderSerializerTests(SimpleTestCase):
    """Structuur-validatie voor de categorie-reorder met optioneel 'all'-token.

    Zonder tenant-context wordt de ownership-check overgeslagen; die wordt via de
    view-/service-tests met DB gedekt. Hier alleen de structuur (ints + ≤1 all).
    """

    def test_valid_list_of_ints(self) -> None:
        serializer = CategoryAllesReorderSerializer(data={"order": [3, 1, 2]})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["order"], [3, 1, 2])

    def test_valid_with_single_all_token(self) -> None:
        """Eén 'all'-token op een positie is geldig en blijft behouden."""
        serializer = CategoryAllesReorderSerializer(data={"order": [3, "all", 1]})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data["order"], [3, "all", 1])

    def test_double_all_token_invalid(self) -> None:
        serializer = CategoryAllesReorderSerializer(data={"order": ["all", 3, "all"]})
        self.assertFalse(serializer.is_valid())
        self.assertIn("order", serializer.errors)

    def test_unknown_string_token_invalid(self) -> None:
        """Een andere string dan 'all' is ongeldig."""
        serializer = CategoryAllesReorderSerializer(data={"order": [3, "nope"]})
        self.assertFalse(serializer.is_valid())
        self.assertIn("order", serializer.errors)

    def test_empty_list_invalid(self) -> None:
        serializer = CategoryAllesReorderSerializer(data={"order": []})
        self.assertFalse(serializer.is_valid())
        self.assertIn("order", serializer.errors)

    def test_missing_order_invalid(self) -> None:
        serializer = CategoryAllesReorderSerializer(data={})
        self.assertFalse(serializer.is_valid())
        self.assertIn("order", serializer.errors)


class CategoryUpdateSerializerTests(SimpleTestCase):
    """Valid + invalid input voor de categorie-PATCH-serializer (COMMIT_4)."""

    def test_valid_hide_products_from_webshop(self) -> None:
        serializer = CategoryUpdateSerializer(data={"hide_products_from_webshop": True})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertTrue(serializer.validated_data["hide_products_from_webshop"])

    def test_partial_only_includes_sent_fields(self) -> None:
        """required=False zonder default: niet-meegestuurde velden ontbreken in validated_data."""
        serializer = CategoryUpdateSerializer(data={"hide_products_from_webshop": False})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIn("hide_products_from_webshop", serializer.validated_data)
        self.assertNotIn("show_in_webshop", serializer.validated_data)

    def test_invalid_boolean_type(self) -> None:
        serializer = CategoryUpdateSerializer(data={"hide_products_from_webshop": "banaan"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("hide_products_from_webshop", serializer.errors)

    def test_valid_hide_products_from_ophaalpunt(self) -> None:
        serializer = CategoryUpdateSerializer(data={"hide_products_from_ophaalpunt": True})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertTrue(serializer.validated_data["hide_products_from_ophaalpunt"])
        self.assertNotIn("hide_products_from_webshop", serializer.validated_data)

    def test_invalid_ophaalpunt_boolean_type(self) -> None:
        serializer = CategoryUpdateSerializer(data={"hide_products_from_ophaalpunt": "banaan"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("hide_products_from_ophaalpunt", serializer.errors)

    def test_blank_name_invalid(self) -> None:
        serializer = CategoryUpdateSerializer(data={"name": "   "})
        self.assertFalse(serializer.is_valid())
        self.assertIn("name", serializer.errors)
