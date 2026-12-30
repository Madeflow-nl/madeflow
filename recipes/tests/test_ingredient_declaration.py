from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_calc import generate_ingredient_declaration_from_percentages


class SimpleRecipeDeclarationTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Decl Testbrood")
        self.flour, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Tarwebloem", defaults={"allergens": ["gluten"]}
        )
        self.water, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Water", defaults={"allergens": []}
        )
        self.salt, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Zout", defaults={"allergens": []}
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.flour, percentage=Decimal("100")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.water, percentage=Decimal("65")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.salt, percentage=Decimal("2")
        )

    def test_sorted_by_percentage_descending(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.recipe)
        parts = [p.strip() for p in result.split(",")]
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0], "<strong>DECL TARWEBLOEM</strong>")
        self.assertEqual(parts[1], "decl water")
        self.assertEqual(parts[2], "decl zout")

    def test_allergens_uppercase_strong(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.recipe)
        self.assertIn("<strong>DECL TARWEBLOEM</strong>", result)

    def test_non_allergens_lowercase(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.recipe)
        self.assertIn("decl water", result)
        self.assertNotIn("Decl Water", result)


class ComposedRecipeDeclarationTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.parent = Recipe.objects.create(tenant=self.tenant, name="Decl Samengesteld")
        self.child = Recipe.objects.create(tenant=self.tenant, name="Decl Voordeeg")

        self.flour, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Roggemeel", defaults={"allergens": ["gluten"]}
        )
        self.water, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Water2", defaults={"allergens": []}
        )
        self.butter, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Boter", defaults={"allergens": ["milk"]}
        )

        # Parent: boter 20%
        RecipeIngredient.objects.create(
            recipe=self.parent, ingredient=self.butter, percentage=Decimal("20")
        )
        # Child: roggemeel 100%, water 60%
        RecipeIngredient.objects.create(
            recipe=self.child, ingredient=self.flour, percentage=Decimal("100")
        )
        RecipeIngredient.objects.create(
            recipe=self.child, ingredient=self.water, percentage=Decimal("60")
        )
        RecipeComposition.objects.create(parent_recipe=self.parent, child_recipe=self.child)

    def test_includes_child_ingredients(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.parent)
        self.assertIn("<strong>DECL ROGGEMEEL</strong>", result)
        self.assertIn("decl water2", result)
        self.assertIn("<strong>DECL BOTER</strong>", result)

    def test_sorted_by_total_percentage(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.parent)
        parts = [p.strip() for p in result.split(",")]
        # roggemeel 100, water 60, boter 20
        self.assertEqual(parts[0], "<strong>DECL ROGGEMEEL</strong>")
        self.assertEqual(parts[1], "decl water2")
        self.assertEqual(parts[2], "<strong>DECL BOTER</strong>")


class DuplicateIngredientDeclarationTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.parent = Recipe.objects.create(tenant=self.tenant, name="Decl Dubbel")
        self.child = Recipe.objects.create(tenant=self.tenant, name="Decl Sub")

        self.flour, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Decl Speltmeel", defaults={"allergens": ["gluten"]}
        )
        # Parent: speltmeel 50%
        RecipeIngredient.objects.create(
            recipe=self.parent, ingredient=self.flour, percentage=Decimal("50")
        )
        # Child: speltmeel 100%
        RecipeIngredient.objects.create(
            recipe=self.child, ingredient=self.flour, percentage=Decimal("100")
        )
        RecipeComposition.objects.create(parent_recipe=self.parent, child_recipe=self.child)

    def test_deduplicated_by_name(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.parent)
        # Should appear only once, with summed percentage (150)
        self.assertEqual(result.count("DECL SPELTMEEL"), 1)

    def test_summed_percentage(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.parent)
        parts = [p.strip() for p in result.split(",")]
        self.assertEqual(len(parts), 1)


class EmptyRecipeDeclarationTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Decl Leeg")

    def test_empty_string(self) -> None:
        result = generate_ingredient_declaration_from_percentages(self.recipe)
        self.assertEqual(result, "")
