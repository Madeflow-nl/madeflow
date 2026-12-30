"""
Tests for nutrition stale-detection and sync to products.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.constants import IngredientCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.nutrition_data import NUTRITION_FIELDS
from recipes.services.sync_detection import check_stale_products
from recipes.services.sync_products import sync_recipe_to_products


class StaleDetectionIngredientTests(TestCase):
    """Test that ingredient changes trigger stale-detection."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="Stale Bloem",
            category=IngredientCategory.BLOEM,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Stale Recept", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Stale Product",
            recipe=self.recipe,
            recipe_synced_at=timezone.now(),
        )

    def test_ingredient_nutrition_change_makes_product_stale(self) -> None:
        """Changing ingredient nutrition should mark linked product as stale."""
        # Modify ingredient nutrition (triggers updated_at change)
        self.bloem.energy_kj = Decimal("9999")
        self.bloem.save(update_fields=["energy_kj", "updated_at"])

        stale = check_stale_products(self.recipe)
        self.assertIn(self.product, stale)

    def test_no_change_product_not_stale(self) -> None:
        """Product synced after all changes should not be stale."""
        # Re-sync after any changes
        self.product.recipe_synced_at = timezone.now()
        self.product.save(update_fields=["recipe_synced_at"])

        stale = check_stale_products(self.recipe)
        self.assertEqual(stale, [])

    def test_recipe_change_still_detected(self) -> None:
        """Recipe-level change (not ingredient) still triggers stale."""
        self.recipe.notes = "updated"
        self.recipe.save(update_fields=["notes", "updated_at"])

        stale = check_stale_products(self.recipe)
        self.assertIn(self.product, stale)

    def test_never_synced_is_stale(self) -> None:
        """Product with recipe_synced_at=None is always stale."""
        self.product.recipe_synced_at = None
        self.product.save(update_fields=["recipe_synced_at"])

        stale = check_stale_products(self.recipe)
        self.assertIn(self.product, stale)

    def test_recipe_without_ingredients_no_crash(self) -> None:
        """Recipe with no ingredients should not crash stale detection."""
        empty_recipe = Recipe.objects.create(
            tenant=self.tenant, name="Empty Recept", final_weight=Decimal("500")
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Empty Recept Product",
            recipe=empty_recipe,
            recipe_synced_at=timezone.now(),
        )
        stale = check_stale_products(empty_recipe)
        self.assertNotIn(product, stale)


class SyncNutritionCompletenessTests(MadeFlowTestCase):
    """Sync mag alleen volledige voedingswaarden naar het product schrijven."""

    NUTRITION = {
        "energy_kj": Decimal("1418"),
        "fat": Decimal("1.0"),
        "saturated_fat": Decimal("0.15"),
        "carbohydrates": Decimal("72.5"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.5"),
        "salt": Decimal("0.01"),
    }

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="Sync Bloem",
            category=IngredientCategory.BLOEM,
            **self.NUTRITION,
        )
        self.zaad = Ingredient.objects.create(
            tenant=self.tenant,
            name="Sync Zaad",
            category=IngredientCategory.OVERIG,
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Sync Recept", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
        )
        self.zaad_line = RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zaad,
            percentage=Decimal("10"),
            is_flour=False,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Sync Product",
            recipe=self.recipe,
        )

    def _fill_zaad(self) -> None:
        for field, value in self.NUTRITION.items():
            setattr(self.zaad, field, value)
        self.zaad.save(update_fields=[*self.NUTRITION, "updated_at"])

    def test_incomplete_recipe_writes_no_nutrition(self) -> None:
        """Een ingredient zonder waarden maakt de tabel onvolledig: product blijft leeg."""
        sync_recipe_to_products(self.recipe)

        self.product.refresh_from_db()
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(self.product, field), field)

    def test_complete_recipe_writes_nutrition(self) -> None:
        """Alle ingredienten gevuld: het product krijgt wel waarden."""
        self._fill_zaad()

        sync_recipe_to_products(self.recipe)

        self.product.refresh_from_db()
        for field in NUTRITION_FIELDS:
            self.assertIsNotNone(getattr(self.product, field), field)

    def test_product_is_cleared_when_recipe_becomes_incomplete(self) -> None:
        """Eerder gevulde waarden worden bij een incompleet recept teruggezet op None."""
        self._fill_zaad()
        sync_recipe_to_products(self.recipe)
        self.product.refresh_from_db()
        self.assertIsNotNone(self.product.energy_kj)

        for field in NUTRITION_FIELDS:
            setattr(self.zaad, field, None)
        self.zaad.save(update_fields=[*NUTRITION_FIELDS, "updated_at"])

        sync_recipe_to_products(self.recipe)

        self.product.refresh_from_db()
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(self.product, field), field)
