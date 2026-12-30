"""Tests for flour percentage validation at save time."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.recipe_create import IngredientInput, create_recipe


class FlourPercentageValidationTests(MadeFlowTestCase):
    """Validate that flour percentages sum to ~100% when saving."""

    def test_valid_flour_100_pct(self) -> None:
        """Flour at exactly 100% should succeed."""
        recipe = create_recipe(
            tenant=self.tenant,
            name="Brood 100",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem", percentage=Decimal("100"), is_flour=True
                ),
                IngredientInput(ingredient_name="Water", percentage=Decimal("65")),
            ],
        )
        self.assertEqual(recipe.name, "Brood 100")

    def test_valid_two_flours_summing_100(self) -> None:
        """Two flours summing to 100% should succeed."""
        recipe = create_recipe(
            tenant=self.tenant,
            name="Brood mix",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem", percentage=Decimal("80"), is_flour=True
                ),
                IngredientInput(
                    ingredient_name="Roggemeel", percentage=Decimal("20"), is_flour=True
                ),
                IngredientInput(ingredient_name="Water", percentage=Decimal("65")),
            ],
        )
        self.assertEqual(recipe.name, "Brood mix")

    def test_valid_within_tolerance(self) -> None:
        """Flour at 99.5% should succeed (within tolerance)."""
        recipe = create_recipe(
            tenant=self.tenant,
            name="Brood afgerond",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem", percentage=Decimal("99.5"), is_flour=True
                ),
                IngredientInput(ingredient_name="Water", percentage=Decimal("65")),
            ],
        )
        self.assertEqual(recipe.name, "Brood afgerond")

    def test_invalid_flour_50_pct(self) -> None:
        """Flour at 50% should fail."""
        with self.assertRaises(ValidationError) as ctx:
            create_recipe(
                tenant=self.tenant,
                name="Fout brood",
                ingredients=[
                    IngredientInput(
                        ingredient_name="Tarwebloem", percentage=Decimal("50"), is_flour=True
                    ),
                    IngredientInput(ingredient_name="Water", percentage=Decimal("65")),
                ],
            )
        self.assertIn("100%", str(ctx.exception))

    def test_invalid_flour_200_pct(self) -> None:
        """Flour at 200% should fail."""
        with self.assertRaises(ValidationError):
            create_recipe(
                tenant=self.tenant,
                name="Fout brood 2",
                ingredients=[
                    IngredientInput(
                        ingredient_name="Tarwebloem", percentage=Decimal("200"), is_flour=True
                    ),
                    IngredientInput(ingredient_name="Water", percentage=Decimal("65")),
                ],
            )

    def test_no_flour_in_percentages_is_refused(self) -> None:
        """Een recept zonder meel in procenten (Glazuur) weigert (productowner 9 dec, "2a"): de motor kan
        het niet rekenen; de bakker zet een meelregel of typt alles in gram."""
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError) as fout:
            create_recipe(
                tenant=self.tenant,
                name="Glazuur",
                ingredients=[
                    IngredientInput(ingredient_name="Suiker", percentage=Decimal("60")),
                    IngredientInput(ingredient_name="Water", percentage=Decimal("40")),
                ],
            )
        self.assertIn(
            "Zet een meelregel in het recept, of typ elke regel in gram.",
            fout.exception.messages[0],
        )
        self.assertFalse(Recipe.objects.filter(name="Glazuur").exists())

    def test_no_flour_in_grams_is_valid(self) -> None:
        """Hetzelfde glazuur in gram is een gramdeeg."""
        recipe = create_recipe(
            tenant=self.tenant,
            name="Glazuur",
            ingredients=[
                IngredientInput(ingredient_name="Suiker", amount_grams=Decimal("600")),
                IngredientInput(ingredient_name="Water", amount_grams=Decimal("400")),
            ],
        )
        self.assertEqual(recipe.rekenwijze, "gram")

    def test_gram_mode_skips_validation(self) -> None:
        """Gram-mode ingredients should not trigger flour validation."""
        recipe = create_recipe(
            tenant=self.tenant,
            name="Gram brood",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("500"),
                    input_mode="gram",
                    is_flour=True,
                ),
                IngredientInput(
                    ingredient_name="Water",
                    amount_grams=Decimal("325"),
                    input_mode="gram",
                ),
            ],
        )
        self.assertEqual(recipe.name, "Gram brood")
