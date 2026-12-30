"""Tests for basisdeeg create/update validation."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeIngredient,
)


class BasisdeegValidationTests(MadeFlowTestCase):
    """Tests for basisdeeg create/update validation."""

    def setUp(self) -> None:
        super().setUp()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        # Basisdeeg recipe
        self.spelt_deeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Spelt Volkoren Deeg",
            final_weight=Decimal("900"),
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )

        # Soaker recipe (afwerking)
        self.soaker = Recipe.objects.create(
            tenant=self.tenant,
            name="Soaker",
            final_weight=Decimal("200"),
        )
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )

        # Second basisdeeg (for double-basisdeeg test)
        self.ander_deeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Ander Deeg",
            final_weight=Decimal("800"),
        )
        RecipeIngredient.objects.create(
            recipe=self.ander_deeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )

    def test_create_wrapper_with_basisdeeg_succeeds(self) -> None:
        """Creating a recipe with 1 basisdeeg + 1 afwerking succeeds."""
        from recipes.services.recipe_create import ComponentInput, create_composed_recipe

        recipe = create_composed_recipe(
            tenant=self.tenant,
            name="Wrapper Brood",
            components=[
                # Het basisdeeg als rest, zoals het scherm (een vast percentage op het basisdeeg
                # is niet eenduidig en weigert sinds 9 dec, de productowner "1a").
                ComponentInput(
                    child_recipe_id=self.spelt_deeg.id,
                    role="basisdeeg",
                    display_order=0,
                ),
                ComponentInput(
                    child_recipe_id=self.soaker.id,
                    role="afwerking",
                    percentage=Decimal("10"),
                    display_order=1,
                ),
            ],
            final_weight=Decimal("900"),
        )

        self.assertEqual(recipe.name, "Wrapper Brood")
        self.assertEqual(recipe.components.count(), 2)
        basisdeeg_comp = recipe.components.get(role="basisdeeg")
        self.assertEqual(basisdeeg_comp.child_recipe, self.spelt_deeg)

    def test_create_two_basisdeeg_fails(self) -> None:
        """Creating a recipe with 2 basisdeeg compositions fails."""
        from django.core.exceptions import ValidationError

        from recipes.services.recipe_create import ComponentInput, create_composed_recipe

        with self.assertRaises(ValidationError) as ctx:
            create_composed_recipe(
                tenant=self.tenant,
                name="Dubbel Basisdeeg",
                components=[
                    ComponentInput(
                        child_recipe_id=self.spelt_deeg.id,
                        role="basisdeeg",
                        percentage=Decimal("50"),
                        display_order=0,
                    ),
                    ComponentInput(
                        child_recipe_id=self.ander_deeg.id,
                        role="basisdeeg",
                        percentage=Decimal("50"),
                        display_order=1,
                    ),
                ],
                final_weight=Decimal("900"),
            )

        self.assertIn("maximaal één basisdeeg", str(ctx.exception))

    def test_create_basisdeeg_with_own_ingredients_succeeds(self) -> None:
        """Creating a recipe with basisdeeg + own ingredients is allowed.

        Wrapper-recepten mogen eigen toevoegingen hebben naast het
        basisdeeg (bijv. Rozijnenbrood wrapt Zondag en voegt Gewelde
        rozijnen toe). De oude constraint die dit blokkeerde is verwijderd.
        """
        from recipes.services.recipe_create import (
            ComponentInput,
            IngredientInput,
            create_recipe_with_components,
        )

        recipe = create_recipe_with_components(
            tenant=self.tenant,
            name="Basisdeeg Met Ingredienten",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    input_mode="pct",
                    is_flour=True,
                ),
            ],
            components=[
                # Het basisdeeg als rest, zoals het scherm (een vast percentage op het basisdeeg
                # is niet eenduidig en weigert sinds 9 dec, de productowner "1a").
                ComponentInput(
                    child_recipe_id=self.spelt_deeg.id,
                    role="basisdeeg",
                    display_order=0,
                ),
            ],
            final_weight=Decimal("900"),
        )

        self.assertIsNotNone(recipe.pk)
        self.assertEqual(recipe.recipe_ingredients.count(), 1)
        self.assertEqual(recipe.components.filter(role="basisdeeg").count(), 1)

    def test_update_wrapper_preserves_basisdeeg(self) -> None:
        """Updating a wrapper recipe preserves the basisdeeg composition."""
        from recipes.services.recipe_create import ComponentInput, create_composed_recipe
        from recipes.services.recipe_structure_update import update_recipe_structure

        wrapper = create_composed_recipe(
            tenant=self.tenant,
            name="Update Test",
            components=[
                # Het basisdeeg als rest, zoals het scherm (een vast percentage op het basisdeeg
                # is niet eenduidig en weigert sinds 9 dec, de productowner "1a").
                ComponentInput(
                    child_recipe_id=self.spelt_deeg.id,
                    role="basisdeeg",
                    display_order=0,
                ),
            ],
            final_weight=Decimal("900"),
        )

        updated = update_recipe_structure(
            recipe=wrapper,
            tenant=self.tenant,
            loaded_updated_at=wrapper.updated_at,
            name="Update Test Renamed",
            component_inputs=[
                # Het basisdeeg als rest, zoals het scherm (een vast percentage op het basisdeeg
                # is niet eenduidig en weigert sinds 9 dec, de productowner "1a").
                ComponentInput(
                    child_recipe_id=self.spelt_deeg.id,
                    role="basisdeeg",
                    display_order=0,
                ),
            ],
        )

        self.assertEqual(updated.name, "Update Test Renamed")
        self.assertEqual(updated.components.count(), 1)
        first_comp = updated.components.first()
        assert first_comp is not None
        self.assertEqual(first_comp.role, "basisdeeg")

    def test_existing_create_flows_unchanged(self) -> None:
        """Normal recipe creation (without basisdeeg) still works."""
        from recipes.services.recipe_create import (
            ComponentInput,
            IngredientInput,
            create_recipe_with_components,
        )

        recipe = create_recipe_with_components(
            tenant=self.tenant,
            name="Normaal Recept",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    input_mode="pct",
                    is_flour=True,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    percentage=Decimal("65"),
                    input_mode="pct",
                ),
            ],
            components=[
                ComponentInput(
                    child_recipe_id=self.soaker.id,
                    role="afwerking",
                    percentage=Decimal("10"),
                    display_order=0,
                ),
            ],
            final_weight=Decimal("500"),
        )

        self.assertEqual(recipe.name, "Normaal Recept")
        self.assertEqual(recipe.recipe_ingredients.count(), 2)
        self.assertEqual(recipe.components.count(), 1)
