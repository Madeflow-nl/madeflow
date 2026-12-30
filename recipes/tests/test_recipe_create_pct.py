"""
Tests for percentage persistence in recipe_create.py.

Verifies that percentage is always computed and stored,
and that amount_grams is preserved as edit hint for gram-mode.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.constants import ComponentRole
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)


class PctInvoerTest(TestCase):
    """Test 1: Opslaan met pct-invoer — percentage gevuld, amount_grams NULL."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_pct_invoer(self) -> None:
        recipe = create_recipe(
            tenant=self.tenant,
            name="Pct brood",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    input_mode="pct",
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    percentage=Decimal("65"),
                    input_mode="pct",
                    display_order=1,
                ),
                IngredientInput(
                    ingredient_name="Zout",
                    percentage=Decimal("2"),
                    input_mode="pct",
                    display_order=2,
                ),
            ],
            final_weight=Decimal("1000"),
        )

        ris = RecipeIngredient.objects.filter(recipe=recipe).order_by("display_order")
        self.assertEqual(ris.count(), 3)

        for ri in ris:
            self.assertIsNotNone(ri.percentage, f"{ri.ingredient.name} missing percentage")
            self.assertIsNone(ri.amount_grams, f"{ri.ingredient.name} has unexpected amount_grams")

        bloem_ri = ris.get(ingredient__name="Tarwebloem")
        self.assertEqual(bloem_ri.percentage, Decimal("100"))

        water_ri = ris.get(ingredient__name="Water / H2O")
        self.assertEqual(water_ri.percentage, Decimal("65"))


class GramInvoerTest(TestCase):
    """Test 2: Opslaan met gram-invoer — percentage berekend, amount_grams bewaard."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_gram_invoer(self) -> None:
        recipe = create_recipe(
            tenant=self.tenant,
            name="Gram brood",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("400"),
                    input_mode="gram",
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    amount_grams=Decimal("240"),
                    input_mode="gram",
                    display_order=1,
                ),
                IngredientInput(
                    ingredient_name="Zout",
                    amount_grams=Decimal("8"),
                    input_mode="gram",
                    display_order=2,
                ),
            ],
            final_weight=Decimal("1000"),
        )

        ris = RecipeIngredient.objects.filter(recipe=recipe).order_by("display_order")

        bloem_ri = ris.get(ingredient__name="Tarwebloem")
        # bloem / bloem = 100%
        self.assertEqual(bloem_ri.percentage, Decimal("100.00"))
        self.assertIsNone(bloem_ri.amount_grams)  # P1 (R11a): een procentregel bewaart geen gram

        water_ri = ris.get(ingredient__name="Water / H2O")
        # 240 / 400 * 100 = 60%
        self.assertEqual(water_ri.percentage, Decimal("60.00"))
        self.assertIsNone(water_ri.amount_grams)

        zout_ri = ris.get(ingredient__name="Zout")
        # 8 / 400 * 100 = 2%
        self.assertEqual(zout_ri.percentage, Decimal("2.00"))
        self.assertIsNone(zout_ri.amount_grams)


class CompositieGramInvoerTest(TestCase):
    """Test 3: Opslaan compositie met gram-invoer — percentage berekend."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg comp gram", final_weight=Decimal("500")
        )
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

    def test_compositie_gram(self) -> None:
        recipe = create_recipe_with_components(
            tenant=self.tenant,
            name="Hoofddeeg comp gram",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("400"),
                    input_mode="gram",
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    amount_grams=Decimal("240"),
                    input_mode="gram",
                    display_order=1,
                ),
            ],
            components=[
                ComponentInput(
                    child_recipe_id=self.voordeeg.id,
                    role=ComponentRole.VOORBEREIDING,
                    amount_grams=Decimal("305"),
                    display_order=0,
                ),
            ],
            final_weight=Decimal("1000"),
        )

        comp = RecipeComposition.objects.get(parent_recipe=recipe)
        # 305 / 400 * 100 = 76.25%
        self.assertEqual(comp.percentage, Decimal("76.25"))
        self.assertIsNone(comp.amount_grams)  # P1 (R11a): het koppel bewaart alleen zijn %


class CompostiePctInvoerTest(TestCase):
    """Test 4: Opslaan compositie met pct-invoer — percentage direct opgeslagen."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg comp pct", final_weight=Decimal("500")
        )
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )

    def test_compositie_pct(self) -> None:
        recipe = create_recipe_with_components(
            tenant=self.tenant,
            name="Hoofddeeg comp pct",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    input_mode="pct",
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    percentage=Decimal("60"),
                    input_mode="pct",
                    display_order=1,
                ),
            ],
            components=[
                ComponentInput(
                    child_recipe_id=self.voordeeg.id,
                    role=ComponentRole.VOORBEREIDING,
                    percentage=Decimal("30"),
                    display_order=0,
                ),
            ],
            final_weight=Decimal("1000"),
        )

        comp = RecipeComposition.objects.get(parent_recipe=recipe)
        self.assertEqual(comp.percentage, Decimal("30"))
        self.assertIsNone(comp.amount_grams)
