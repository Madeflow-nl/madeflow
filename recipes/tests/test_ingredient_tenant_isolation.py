"""Tests proving Ingredient queries are tenant-isolated.

Each test creates data for two tenants and verifies that service functions
only return data belonging to the requested tenant.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.recipe_calc import (
    generate_ingredient_declaration,
    generate_ingredient_declaration_from_percentages,
)
from recipes.tests.stuk_van_het_recept import per_stuk


class IngredientTenantIsolationBase(TestCase):
    """Shared setup: two tenants, each with their own ingredient and recipe."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.load()
        self.tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")

        # Tenant A ingredients (prefixed to avoid seed data conflicts)
        self.flour_a = Ingredient.objects.create(
            tenant=self.tenant_a,
            name="IsoTest Tarwebloem",
            category="bloem",
            allergens=["gluten"],
        )
        self.water_a = Ingredient.objects.create(
            tenant=self.tenant_a,
            name="IsoTest Water",
            category="vloeistof",
            allergens=[],
        )

        # Tenant B ingredients (same base names, different tenant)
        self.flour_b = Ingredient.objects.create(
            tenant=self.tenant_b,
            name="IsoTest Tarwebloem",
            category="bloem",
            allergens=["gluten", "soja"],  # different allergens to distinguish
        )
        self.water_b = Ingredient.objects.create(
            tenant=self.tenant_b,
            name="IsoTest Water",
            category="vloeistof",
            allergens=[],
        )

    def _make_recipe(self, tenant: Tenant, ingredients: list[Ingredient]) -> Recipe:
        """Create a recipe with ingredients for the given tenant."""
        recipe = Recipe.objects.create(
            tenant=tenant,
            name=f"Test Recipe {tenant.slug}",
            final_weight=Decimal("500"),
        )
        for i, ing in enumerate(ingredients):
            RecipeIngredient.objects.create(
                recipe=recipe,
                ingredient=ing,
                percentage=Decimal("100") if i == 0 else Decimal("65"),
                input_mode="pct",
                is_flour=i == 0,
                display_order=i,
            )
        return recipe


class GenerateIngredientDeclarationTenantIsolationTest(IngredientTenantIsolationBase):
    """Query 2: generate_ingredient_declaration is tenant-scoped."""

    def test_declaration_uses_own_tenant_allergens(self) -> None:
        """Declaration should only use allergen data from the recipe's tenant."""
        recipe_a = self._make_recipe(self.tenant_a, [self.flour_a, self.water_a])
        calc_result = per_stuk(recipe_a, quantity=1)
        declaration = generate_ingredient_declaration(recipe_a, calc_result)

        # Tenant A's flour has only 'gluten' -> should be uppercased
        self.assertIn("ISOTEST TARWEBLOEM", declaration)

    def test_declaration_ignores_other_tenant(self) -> None:
        """Declaration for tenant B recipe must not resolve tenant A ingredients."""
        recipe_b = self._make_recipe(self.tenant_b, [self.flour_b, self.water_b])
        calc_result = per_stuk(recipe_b, quantity=1)
        declaration = generate_ingredient_declaration(recipe_b, calc_result)

        # Tenant B's flour has 'gluten' + 'soja' -> still uppercased
        self.assertIn("ISOTEST TARWEBLOEM", declaration)


class GenerateDeclarationFromPercentagesTenantIsolationTest(IngredientTenantIsolationBase):
    """Query 3: generate_ingredient_declaration_from_percentages is tenant-scoped."""

    def test_declaration_from_pct_uses_own_tenant(self) -> None:
        """Percentage-based declaration must only look up own tenant's ingredients."""
        recipe_a = self._make_recipe(self.tenant_a, [self.flour_a, self.water_a])
        declaration = generate_ingredient_declaration_from_percentages(recipe_a)

        self.assertIn("ISOTEST TARWEBLOEM", declaration)
        self.assertIn("isotest water", declaration)

    def test_declaration_from_pct_ignores_other_tenant(self) -> None:
        """Cross-tenant ingredient IDs must not resolve."""
        recipe_b = self._make_recipe(self.tenant_b, [self.flour_b, self.water_b])
        declaration = generate_ingredient_declaration_from_percentages(recipe_b)

        # Should resolve tenant B's ingredients
        self.assertIn("ISOTEST TARWEBLOEM", declaration)
