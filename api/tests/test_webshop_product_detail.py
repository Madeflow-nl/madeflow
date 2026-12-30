"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductOption,
    ProductPrice,
)


class ProductSerializerDetailFieldsTest(TestCase):
    """Tests for new detail fields on ProductSerializer."""

    def setUp(self) -> None:
        from api.serializers import ProductSerializer

        self.ProductSerializer = ProductSerializer
        self.tenant = Tenant.objects.get(pk=1)
        self.product = Product.objects.create(
            name="Spelt Volkoren",
            ingredients_text="Speltvolkorenmeel, water, zuurdesem, zeezout",
            allergens=["gluten"],
            weight_grams=780,
            weight_display="± 780 g",
            tags=["Biologisch", "Desembrood"],
            tenant=self.tenant,
        )
        # Create retail price
        self.category = PriceCategory.objects.get(slug="retail")
        ProductPrice.objects.create(
            product=self.product,
            category=self.category,
            price=Decimal("6.50"),
        )

    def test_includes_new_fields(self) -> None:
        """Serializer output includes all new fields."""
        data = self.ProductSerializer(self.product).data
        self.assertIn("ingredients_text", data)
        self.assertIn("allergens", data)
        self.assertIn("allergen_labels", data)
        self.assertIn("weight_grams", data)
        self.assertIn("weight_display", data)
        self.assertIn("tags", data)
        self.assertIn("price_per_kg", data)

    def test_allergen_labels_translates_codes(self) -> None:
        """Allergen codes are translated to Dutch labels."""
        data = self.ProductSerializer(self.product).data
        self.assertEqual(data["allergen_labels"], ["Gluten"])

    def test_allergen_labels_empty_when_no_allergens(self) -> None:
        """Empty allergens returns empty labels list."""
        self.product.allergens = []
        self.product.save()
        data = self.ProductSerializer(self.product).data
        self.assertEqual(data["allergen_labels"], [])

    def test_allergen_labels_skips_unknown_codes(self) -> None:
        """Unknown codes are silently skipped."""
        self.product.allergens = ["gluten", "unknown_code"]
        data = self.ProductSerializer(self.product).data
        self.assertEqual(data["allergen_labels"], ["Gluten"])

    def test_price_per_kg_calculated(self) -> None:
        """Price per kg is calculated from retail price and weight."""
        data = self.ProductSerializer(self.product).data
        # 6.50 / 0.78 = 8.33 (rounded)
        self.assertEqual(data["price_per_kg"], "8.33")

    def test_price_per_kg_null_without_weight(self) -> None:
        """Price per kg is null when weight_grams is None."""
        self.product.weight_grams = None
        self.product.save()
        data = self.ProductSerializer(self.product).data
        self.assertIsNone(data["price_per_kg"])

    def test_price_per_kg_null_without_price(self) -> None:
        """Price per kg is null when no retail price exists."""
        ProductPrice.objects.all().delete()
        data = self.ProductSerializer(self.product).data
        self.assertIsNone(data["price_per_kg"])

    def test_backward_compatible(self) -> None:
        """Product without detail fields still serializes correctly."""
        product = Product.objects.create(name="Simpel Product", tenant=self.tenant)
        data = self.ProductSerializer(product).data
        self.assertEqual(data["ingredients_text"], "")
        self.assertEqual(data["allergens"], [])
        self.assertEqual(data["allergen_labels"], [])
        self.assertIsNone(data["weight_grams"])
        self.assertEqual(data["weight_display"], "")
        self.assertEqual(data["tags"], [])
        self.assertIsNone(data["price_per_kg"])


class WebshopVariantTest(TestCase):
    """Test webshop product API with variants."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail_category = PriceCategory.objects.get(slug="retail")
        self.category = ProductCategory.objects.create(
            name="Brood", slug="brood-v", is_active=True, show_in_pos=True, tenant=self.tenant
        )
        self.parent = Product.objects.create(
            name="Zuurdesem", sku="ZD01", is_active=True, tenant=self.tenant
        )
        self.parent.categories.add(self.category)
        ProductPrice.objects.create(
            product=self.parent, category=self.retail_category, price=Decimal("5.00")
        )

        # Create variant (child)
        self.variant = Product.objects.create(
            name="Zuurdesem",
            sku="ZD01-H",
            variant_name="Heel",
            parent=self.parent,
            is_active=True,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.variant, category=self.retail_category, price=Decimal("7.00")
        )

    def test_product_list_hides_children(self) -> None:
        """Webshop product list only shows parents."""
        response = self.client.get("/api/products/")
        product_ids = [p["id"] for p in response.json()]
        self.assertIn(self.parent.id, product_ids)
        self.assertNotIn(self.variant.id, product_ids)

    def test_product_detail_includes_variants(self) -> None:
        """Product detail includes active variants with prices."""
        response = self.client.get("/api/products/")
        parent_data = next(p for p in response.json() if p["id"] == self.parent.id)
        self.assertIn("variants", parent_data)
        self.assertEqual(len(parent_data["variants"]), 1)
        self.assertEqual(parent_data["variants"][0]["variant_name"], "Heel")
        self.assertEqual(parent_data["variants"][0]["price"], "7.00")

    def test_product_detail_includes_options(self) -> None:
        """Product detail includes active options."""
        ProductOption.objects.create(
            product=self.parent,
            name="Gesneden",
            price_adjustment=Decimal("0.50"),
            is_active=True,
        )
        response = self.client.get("/api/products/")
        parent_data = next(p for p in response.json() if p["id"] == self.parent.id)
        self.assertIn("options", parent_data)
        self.assertEqual(len(parent_data["options"]), 1)
        self.assertEqual(parent_data["options"][0]["name"], "Gesneden")

    def test_inactive_variant_hidden(self) -> None:
        """Inactive variant is not shown in product detail."""
        self.variant.is_active = False
        self.variant.save()
        response = self.client.get("/api/products/")
        parent_data = next(p for p in response.json() if p["id"] == self.parent.id)
        self.assertEqual(len(parent_data["variants"]), 0)

    def test_inactive_option_hidden(self) -> None:
        """Inactive option is not shown in product detail."""
        ProductOption.objects.create(
            product=self.parent,
            name="Inactief",
            price_adjustment=Decimal("0.00"),
            is_active=False,
        )
        response = self.client.get("/api/products/")
        parent_data = next(p for p in response.json() if p["id"] == self.parent.id)
        self.assertEqual(len(parent_data["options"]), 0)


class ProductNutritionSerializerTests(MadeFlowTestCase):
    """Test nutrition fields in the webshop ProductSerializer."""

    def _serialize(self, product: Product) -> dict:  # type: ignore[type-arg]
        from api.serializers import ProductSerializer

        return dict(ProductSerializer(product, context={"request": None}).data)

    def test_nutrition_fields_in_response(self) -> None:
        """All 7 fields + kcal + per_piece present in serialized output."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Nutrition Product",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
            weight_grams=500,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )
        data = self._serialize(product)
        self.assertEqual(float(data["energy_kj"]), 1418.0)
        self.assertAlmostEqual(data["energy_kcal"], 1418 / 4.184, places=0)
        self.assertIsNotNone(data["nutritional_values_per_piece"])
        pp = data["nutritional_values_per_piece"]
        # Per piece (500g) should be 5x per 100g
        self.assertAlmostEqual(pp["fat"], 1.0 * 5, places=1)

    def test_nevo_vermelding_alleen_bij_waarden_uit_een_recept(self) -> None:
        """voeding_uit_recept is waar met recept, sync en waarden; anders onwaar."""
        from django.utils import timezone

        from recipes.models import Recipe

        recept = Recipe.objects.create(tenant=self.tenant, name="Testrecept")
        product = Product.objects.create(
            tenant=self.tenant, name="Receptbrood", energy_kj=Decimal("1000")
        )
        self.assertFalse(self._serialize(product)["voeding_uit_recept"])
        product.recipe = recept
        product.recipe_synced_at = timezone.now()
        product.save(update_fields=["recipe", "recipe_synced_at"])
        self.assertTrue(self._serialize(product)["voeding_uit_recept"])
        product.energy_kj = None
        product.save(update_fields=["energy_kj"])
        self.assertFalse(self._serialize(product)["voeding_uit_recept"])

    def test_null_nutrition_no_kcal_no_per_piece(self) -> None:
        """No nutrition -> kcal and per_piece are None."""
        product = Product.objects.create(tenant=self.tenant, name="Empty Product", weight_grams=500)
        data = self._serialize(product)
        self.assertIsNone(data["energy_kj"])
        self.assertIsNone(data["energy_kcal"])
        self.assertIsNone(data["nutritional_values_per_piece"])

    def test_no_weight_no_per_piece(self) -> None:
        """Nutrition but no weight_grams -> per_piece is None."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="No Weight Product",
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        data = self._serialize(product)
        self.assertIsNotNone(data["energy_kcal"])
        self.assertIsNone(data["nutritional_values_per_piece"])
