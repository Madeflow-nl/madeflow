"""
Tests for linked edit save logic (Option A: modify, Option B: copy).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.models import Ingredient, PreparationStep, Recipe
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_composed_recipe,
    create_recipe,
)


def _met_guard(payload: dict[str, Any], recipe_id: int) -> dict[str, Any]:
    """De stale-write-guard die structure-update vraagt (het oude ``update/`` is weg, COMMIT_15)."""
    from recipes.models import Recipe

    return {**payload, "loaded_updated_at": Recipe.objects.get(pk=recipe_id).updated_at.isoformat()}


class TestSaveModifiedChildRecipe(TestCase):
    """Optie A: basisrecept aanpassen bij opslaan."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

        # Create ingredients
        self.tarwebloem = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Tarwebloem",
            defaults={"category": "bloem"},
        )[0]
        self.water = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Water / H2O",
            defaults={"category": "vloeistof"},
        )[0]
        self.roggemeel = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Roggemeel",
            defaults={"category": "bloem"},
        )[0]

        # Create a child recipe (voordeeg)
        self.child_recipe = create_recipe(
            tenant=self.tenant,
            name="Roggedesem Modify Test",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    amount_grams=Decimal("100"),
                    is_flour=True,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    amount_grams=Decimal("100"),
                    is_flour=False,
                ),
            ],
        )

        # Create a parent recipe using the child
        self.parent_recipe = create_composed_recipe(
            tenant=self.tenant,
            name="Parent Modify Test",
            components=[
                ComponentInput(
                    child_recipe_id=self.child_recipe.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                    amount_grams=Decimal("200"),
                ),
            ],
            final_weight=Decimal("500"),
        )

    def test_modified_child_updates_ingredients(self) -> None:
        """Save met modified_child_recipes updatet de ingredienten van het child recipe."""
        # Build payload with modified_child_recipes
        payload = {
            "name": "Parent Modify Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "200",
                },
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": self.child_recipe.id,
                    "ingredients": [
                        {
                            "ingredient_id": self.roggemeel.id,
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "150",  # Changed from 100 to 150
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_id": self.water.id,
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "150",  # Changed from 100 to 150
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify child recipe ingredients were updated
        self.child_recipe.refresh_from_db()
        child_ingredients = list(self.child_recipe.recipe_ingredients.order_by("display_order"))

        # Een deeg met meel bewaart per regel alleen het percentage (P1, COMMIT_R6f); de getypte
        # grammen komen terug als batch van het subrecept.
        self.assertEqual(len(child_ingredients), 2)
        self.assertEqual(child_ingredients[0].ingredient.name, "Roggemeel")
        self.assertEqual(child_ingredients[0].percentage, Decimal("100"))
        self.assertEqual(child_ingredients[1].ingredient.name, "Water / H2O")
        self.assertEqual(child_ingredients[1].percentage, Decimal("100"))
        self.assertEqual(self.child_recipe.batch_g, Decimal("300"))

    def test_gedeeld_subrecept_wordt_vanuit_de_ouder_geweigerd(self) -> None:
        """V-kindregel (COMMIT_R6f): een subrecept met twee ouders wijzigt niet vanuit één ouder,
        ook niet als het scherm het toch stuurt; niets bewaard. In een proef kan het wel (B8b)."""
        # Create another parent using the same child
        other_parent = create_composed_recipe(
            tenant=self.tenant,
            name="Other Parent Test",
            components=[
                ComponentInput(
                    child_recipe_id=self.child_recipe.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                    amount_grams=Decimal("200"),
                ),
            ],
            final_weight=Decimal("600"),
        )

        # Modify child via first parent
        payload = {
            "name": "Parent Modify Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "200",
                },
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": self.child_recipe.id,
                    "ingredients": [
                        {
                            "ingredient_id": self.roggemeel.id,
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "200",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_id": self.water.id,
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "200",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("ook in een ander recept", response.json()["error"])

        other_parent.refresh_from_db()
        other_comp = other_parent.components.first()
        assert other_comp is not None
        self.assertEqual(other_comp.child_recipe_id, self.child_recipe.id)
        # P1 (R11a): een procentregel bewaart geen gram; het deeg is 100 % meel op een batch van 200 g.
        roggemeel_ing = self.child_recipe.recipe_ingredients.get(ingredient__name="Roggemeel")
        self.assertEqual(roggemeel_ing.percentage, Decimal("100"))
        self.child_recipe.refresh_from_db()
        self.assertEqual(self.child_recipe.batch_g, Decimal("200"))

    def test_modified_child_must_be_actual_child(self) -> None:
        """recipe_id moet een daadwerkelijk child zijn van dit parent."""
        # Create an unrelated recipe
        unrelated = create_recipe(
            tenant=self.tenant,
            name="Unrelated Recipe",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("100"),
                ),
            ],
        )

        payload = {
            "name": "Parent Modify Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "200",
                },
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": unrelated.id,  # Not a child of this parent!
                    "ingredients": [
                        {
                            "ingredient_name": "Tarwebloem",
                            "amount_grams": "999",
                            "is_flour": True,
                            "display_order": 0,
                        },
                    ],
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertIn("not a child", data["error"])


class TestSaveNewChildRecipe(TestCase):
    """Optie B: kopie maken bij opslaan."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

        # Create ingredients
        self.roggemeel = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Roggemeel",
            defaults={"category": "bloem"},
        )[0]
        self.water = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Water / H2O",
            defaults={"category": "vloeistof"},
        )[0]

        # Create a child recipe (voordeeg)
        self.child_recipe = create_recipe(
            tenant=self.tenant,
            name="Roggedesem Copy Test",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    amount_grams=Decimal("100"),
                    is_flour=True,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    amount_grams=Decimal("100"),
                    is_flour=False,
                ),
            ],
        )

        # Create a parent recipe using the child
        self.parent_recipe = create_composed_recipe(
            tenant=self.tenant,
            name="Parent Copy Test",
            components=[
                ComponentInput(
                    child_recipe_id=self.child_recipe.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                    amount_grams=Decimal("200"),
                ),
            ],
            final_weight=Decimal("500"),
        )

    def test_new_child_creates_recipe(self) -> None:
        """Save met new_recipe in components maakt een nieuw recept aan."""
        # Build payload with a new_recipe (simulating copy)
        payload = {
            "name": "Parent Copy Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "new_recipe": {
                        "name": "Versie 2 - Roggedesem Copy Test",
                        "ingredients": [
                            {
                                "ingredient_name": "Roggemeel",
                                "amount_grams": "150",
                                "is_flour": True,
                                "display_order": 0,
                            },
                            {
                                "ingredient_name": "Water / H2O",
                                "amount_grams": "150",
                                "is_flour": False,
                                "display_order": 1,
                            },
                        ],
                    },
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify new recipe was created
        new_recipe = Recipe.objects.get(tenant=self.tenant, name="Versie 2 - Roggedesem Copy Test")
        self.assertIsNotNone(new_recipe)

        # Verify new recipe has correct ingredients
        new_ingredients = list(new_recipe.recipe_ingredients.order_by("display_order"))
        self.assertEqual(len(new_ingredients), 2)
        self.assertEqual(new_ingredients[0].ingredient.name, "Roggemeel")
        # P1 (R11a): per regel het %, de batch zoals getypt (150 + 150 g).
        self.assertEqual(new_ingredients[0].percentage, Decimal("100"))
        self.assertEqual(new_recipe.batch_g, Decimal("300"))

    def test_new_child_updates_composition(self) -> None:
        """Na optie B linkt de composition naar het nieuwe recept."""
        payload = {
            "name": "Parent Copy Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "new_recipe": {
                        "name": "Versie 2 - Copy Composition Test",
                        "ingredients": [
                            {
                                "ingredient_name": "Roggemeel",
                                "amount_grams": "150",
                                "is_flour": True,
                                "display_order": 0,
                            },
                        ],
                    },
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify composition now points to new recipe
        self.parent_recipe.refresh_from_db()
        comp = self.parent_recipe.components.first()
        self.assertIsNotNone(comp)
        assert comp is not None
        self.assertEqual(comp.child_recipe.name, "Versie 2 - Copy Composition Test")

    def test_original_child_unchanged(self) -> None:
        """Na optie B is het originele child recipe ongewijzigd."""
        # Store original values
        original_count = self.child_recipe.recipe_ingredients.count()
        original_roggemeel = self.child_recipe.recipe_ingredients.get(
            ingredient__name="Roggemeel"
        ).amount_grams

        payload = {
            "name": "Parent Copy Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "new_recipe": {
                        "name": "Versie 2 - Original Unchanged Test",
                        "ingredients": [
                            {
                                "ingredient_name": "Roggemeel",
                                "amount_grams": "999",  # Different amount
                                "is_flour": True,
                                "display_order": 0,
                            },
                        ],
                    },
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify original child is unchanged
        self.child_recipe.refresh_from_db()
        self.assertEqual(self.child_recipe.recipe_ingredients.count(), original_count)
        roggemeel_ing = self.child_recipe.recipe_ingredients.get(ingredient__name="Roggemeel")
        self.assertEqual(roggemeel_ing.amount_grams, original_roggemeel)

    def test_new_child_name_conflict(self) -> None:
        """Naam die al bestaat voor deze tenant geeft error."""
        # Create a recipe with the target name
        Recipe.objects.create(
            tenant=self.tenant,
            name="Existing Recipe Name",
        )

        payload = {
            "name": "Parent Copy Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "new_recipe": {
                        "name": "Existing Recipe Name",  # Conflict!
                        "ingredients": [
                            {
                                "ingredient_name": "Roggemeel",
                                "amount_grams": "100",
                                "is_flour": True,
                                "display_order": 0,
                            },
                        ],
                    },
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        # The creation of a recipe with an existing name should fail
        # Note: This depends on the Recipe model having unique_together on (tenant, name)
        self.assertEqual(response.status_code, 400)

    def test_combined_modify_and_copy(self) -> None:
        """Een parent met twee linked cards: optie A voor ene, optie B voor andere."""
        # Het subrecept hoort alleen bij deze ouder: een gedeeld subrecept wijzigt niet vanuit
        # één ouder (V-kindregel, COMMIT_R6f).
        self.parent_recipe.delete()
        # Create a second child recipe
        child2 = create_recipe(
            tenant=self.tenant,
            name="Second Child Recipe",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("100"),
                    is_flour=True,
                ),
            ],
        )

        # Create parent with two children
        parent = create_composed_recipe(
            tenant=self.tenant,
            name="Parent Two Children",
            components=[
                ComponentInput(
                    child_recipe_id=self.child_recipe.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                    amount_grams=Decimal("200"),
                ),
                ComponentInput(
                    child_recipe_id=child2.id,
                    role="afwerking",
                    is_main_dough_ingredient=False,
                    display_order=1,
                    amount_grams=Decimal("100"),
                ),
            ],
            final_weight=Decimal("600"),
        )

        # Modify first child (Option A), copy second child (Option B)
        payload = {
            "name": "Parent Two Children",
            "final_weight": "600",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "200",
                },
                {
                    "role": "afwerking",
                    "is_main_dough_ingredient": False,
                    "display_order": 1,
                    "new_recipe": {
                        "name": "Versie 2 - Second Child Recipe",
                        "ingredients": [
                            {
                                "ingredient_name": "Tarwebloem",
                                "amount_grams": "150",
                                "is_flour": True,
                                "display_order": 0,
                            },
                        ],
                    },
                },
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": self.child_recipe.id,
                    "ingredients": [
                        {
                            "ingredient_id": self.roggemeel.id,
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "250",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_id": self.water.id,
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "250",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[parent.id]),
            data=json.dumps(_met_guard(payload, parent.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Verify first child was modified
        self.child_recipe.refresh_from_db()
        roggemeel_ing = self.child_recipe.recipe_ingredients.get(ingredient__name="Roggemeel")
        self.assertEqual(roggemeel_ing.percentage, Decimal("100"))
        self.assertEqual(self.child_recipe.batch_g, Decimal("500"))

        # Verify second child was copied (new recipe exists)
        new_recipe = Recipe.objects.get(tenant=self.tenant, name="Versie 2 - Second Child Recipe")
        self.assertIsNotNone(new_recipe)

        # Verify original second child is unchanged
        child2.refresh_from_db()
        tarwe_ing = child2.recipe_ingredients.get(ingredient__name="Tarwebloem")
        self.assertEqual(tarwe_ing.percentage, Decimal("100"))  # P1 (R11a): geen gram per regel
        self.assertEqual(child2.batch_g, Decimal("100"))


class TestSaveTransactionIntegrity(TestCase):
    """Als iets faalt wordt alles teruggedraaid."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

        # Create ingredients
        self.roggemeel = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Roggemeel",
            defaults={"category": "bloem"},
        )[0]
        self.water = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Water / H2O",
            defaults={"category": "vloeistof"},
        )[0]

        # Create a child recipe
        self.child_recipe = create_recipe(
            tenant=self.tenant,
            name="Transaction Test Child",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    amount_grams=Decimal("100"),
                    is_flour=True,
                ),
            ],
        )

        # Create a parent recipe
        self.parent_recipe = create_composed_recipe(
            tenant=self.tenant,
            name="Transaction Test Parent",
            components=[
                ComponentInput(
                    child_recipe_id=self.child_recipe.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                    amount_grams=Decimal("100"),
                ),
            ],
            final_weight=Decimal("500"),
        )

    def test_empty_lists_no_error(self) -> None:
        """Save met lege modified/new lists werkt gewoon."""
        payload = {
            "name": "Transaction Test Parent",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "100",
                },
            ],
            "modified_child_recipes": [],
            "new_child_recipes": [],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200, response.content)

    def test_save_without_linked_edit_fields(self) -> None:
        """Backwards compatible: save zonder de nieuwe velden werkt."""
        payload = {
            "name": "Transaction Test Parent",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "100",
                },
            ],
            # Note: no modified_child_recipes or new_child_recipes
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

    def test_failed_child_update_rolls_back_parent(self) -> None:
        """Als child update faalt, is ook de parent save teruggedraaid."""
        # Store original parent name
        original_name = self.parent_recipe.name

        payload = {
            "name": "New Parent Name Should Rollback",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": self.child_recipe.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "100",
                },
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": 999999,  # Non-existent child - should fail
                    "ingredients": [
                        {
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "100",
                            "is_flour": True,
                            "display_order": 0,
                        },
                    ],
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.parent_recipe.id]),
            data=json.dumps(_met_guard(payload, self.parent_recipe.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)

        # Verify parent was NOT updated (rollback worked)
        self.parent_recipe.refresh_from_db()
        self.assertEqual(self.parent_recipe.name, original_name)


class TestPreparationStepsSubRecipes(TestCase):
    """Tests for preparation steps on sub-recipes (voorbereiding/afwerking)."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

        self.tarwebloem = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Tarwebloem",
            defaults={"category": "bloem"},
        )[0]
        self.water = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Water / H2O",
            defaults={"category": "vloeistof"},
        )[0]
        self.roggemeel = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Roggemeel",
            defaults={"category": "bloem"},
        )[0]

    def test_create_recipe_with_sub_recipe_preparation_steps(self) -> None:
        """New sub-recipe gets its own preparation steps on create."""
        payload = {
            "name": "Brood met Voordeeg PrepSteps",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "pct",
            "ingredients": [
                {
                    "ingredient_name": "Tarwebloem",
                    "percentage": "100",
                    "is_flour": True,
                    "display_order": 0,
                },
                {
                    "ingredient_name": "Water / H2O",
                    "percentage": "65",
                    "is_flour": False,
                    "display_order": 1,
                },
            ],
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "percentage": "50",
                    "new_recipe": {
                        "name": "Voordeeg PrepSteps Test",
                        "ingredients": [
                            {
                                "ingredient_name": "Roggemeel",
                                "percentage": "100",
                                "is_flour": True,
                                "display_order": 0,
                            },
                            {
                                "ingredient_name": "Water / H2O",
                                "percentage": "100",
                                "is_flour": False,
                                "display_order": 1,
                            },
                        ],
                        "preparation_steps": [
                            {
                                "instruction": "Meng roggemeel en water",
                                "duration_minutes": 5,
                                "temperature": None,
                                "display_order": 0,
                            },
                            {
                                "instruction": "Laat 16 uur rijzen",
                                "duration_minutes": 960,
                                "temperature": 20,
                                "display_order": 1,
                            },
                        ],
                    },
                },
            ],
            "preparation_steps": [
                {
                    "instruction": "Kneed het hoofddeeg 10 minuten",
                    "duration_minutes": 10,
                    "temperature": None,
                    "display_order": 0,
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        parent = Recipe.objects.get(pk=data["id"])

        # Main recipe has 1 preparation step
        main_steps = list(parent.preparation_steps.order_by("display_order"))
        self.assertEqual(len(main_steps), 1)
        self.assertEqual(main_steps[0].instruction, "Kneed het hoofddeeg 10 minuten")

        # Sub-recipe has 2 preparation steps
        comp = parent.components.first()
        assert comp is not None  # for mypy
        child = comp.child_recipe
        child_steps = list(child.preparation_steps.order_by("display_order"))
        self.assertEqual(len(child_steps), 2)
        self.assertEqual(child_steps[0].instruction, "Meng roggemeel en water")
        self.assertEqual(child_steps[0].duration_minutes, 5)
        self.assertEqual(child_steps[1].instruction, "Laat 16 uur rijzen")
        self.assertEqual(child_steps[1].duration_minutes, 960)
        self.assertEqual(child_steps[1].temperature, 20)

    def test_modified_child_recipe_preparation_steps(self) -> None:
        """Modified child recipe gets updated preparation steps."""
        # Create child recipe with initial steps
        child = create_recipe(
            tenant=self.tenant,
            name="Roggedesem PrepSteps",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    amount_grams=Decimal("100"),
                    is_flour=True,
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    amount_grams=Decimal("100"),
                    is_flour=False,
                ),
            ],
        )
        PreparationStep.objects.create(
            recipe=child,
            instruction="Oude stap",
            display_order=0,
        )

        # Create parent
        parent = create_composed_recipe(
            tenant=self.tenant,
            name="Parent PrepSteps Test",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                    amount_grams=Decimal("200"),
                ),
            ],
            final_weight=Decimal("500"),
        )

        # Update with modified_child_recipes including new preparation_steps
        payload = {
            "name": "Parent PrepSteps Test",
            "final_weight": "500",
            "production_loss": "5",
            "bake_loss": "10",
            "input_mode": "gram",
            "components": [
                {
                    "child_recipe_id": child.id,
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "amount_grams": "200",
                },
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": child.id,
                    "ingredients": [
                        {
                            "ingredient_id": self.roggemeel.id,
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "100",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_id": self.water.id,
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "100",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                    "preparation_steps": [
                        {
                            "instruction": "Nieuwe stap 1",
                            "duration_minutes": 5,
                            "temperature": None,
                            "display_order": 0,
                        },
                        {
                            "instruction": "Nieuwe stap 2",
                            "duration_minutes": 30,
                            "temperature": 25,
                            "display_order": 1,
                        },
                    ],
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[parent.id]),
            data=json.dumps(_met_guard(payload, parent.id)),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)

        # Old step should be replaced by new steps
        child.refresh_from_db()
        steps = list(child.preparation_steps.order_by("display_order"))
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0].instruction, "Nieuwe stap 1")
        self.assertEqual(steps[1].instruction, "Nieuwe stap 2")
        self.assertEqual(steps[1].temperature, 25)

    def test_sub_recipe_steps_loaded_on_edit(self) -> None:
        """When loading a recipe for editing, sub-recipe steps are included."""
        # Create child with steps
        child = create_recipe(
            tenant=self.tenant,
            name="Voordeeg Load Test",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    percentage=Decimal("100"),
                    is_flour=True,
                ),
            ],
        )
        PreparationStep.objects.create(
            recipe=child,
            instruction="Meng alles",
            duration_minutes=5,
            display_order=0,
        )
        PreparationStep.objects.create(
            recipe=child,
            instruction="Laat rijzen",
            duration_minutes=720,
            temperature=22,
            display_order=1,
        )

        parent = create_composed_recipe(
            tenant=self.tenant,
            name="Parent Load Test",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    is_main_dough_ingredient=True,
                    display_order=0,
                ),
            ],
            final_weight=Decimal("500"),
        )

        response = self.client.get(
            reverse("recipes:api_recipe_detail", args=[parent.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Check sub-recipe preparation steps in API response
        comp = data["components"][0]
        self.assertEqual(len(comp["preparation_steps"]), 2)
        self.assertEqual(comp["preparation_steps"][0]["instruction"], "Meng alles")
        self.assertEqual(comp["preparation_steps"][1]["instruction"], "Laat rijzen")
        self.assertEqual(comp["preparation_steps"][1]["temperature"], 22)
