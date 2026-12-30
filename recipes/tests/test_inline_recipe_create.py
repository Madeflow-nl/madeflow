"""
Tests for inline sub-recipe creation via the wizard.

These tests simulate the payload that the frontend sends when a baker
creates a new sub-recipe inline (via the "als nieuw recept aanmaken"
autocomplete option) and then saves the parent recipe.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.models import Ingredient, Recipe, RecipeComposition


class TestInlineRecipeCreate(TestCase):
    """Test inline sub-recipe creation via the wizard save endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="testuser", password="testpass")

    def _create_payload(
        self,
        *,
        name: str = "Roggebrood",
        ingredients: list[dict[str, object]] | None = None,
        inline_children: list[dict[str, object]] | None = None,
    ) -> dict[str, object]:
        """Build a save payload matching the frontend buildSavePayload format."""
        if ingredients is None:
            ingredients = [
                {
                    "ingredient_name": "Tarwebloem",
                    "amount_grams": "500",
                    "input_mode": "gram",
                    "is_flour": True,
                    "display_order": 0,
                },
                {
                    "ingredient_name": "Water / H2O",
                    "amount_grams": "325",
                    "input_mode": "gram",
                    "is_flour": False,
                    "display_order": 1,
                },
            ]

        components: list[dict[str, object]] = []
        if inline_children:
            for i, child in enumerate(inline_children):
                components.append(
                    {
                        "role": "voorbereiding",
                        "is_main_dough_ingredient": True,
                        "display_order": i,
                        "new_recipe": child,
                    }
                )

        payload: dict[str, object] = {
            "name": name,
            "production_loss": "2",
            "bake_loss": "2",
            "input_mode": "gram",
        }
        if ingredients:
            payload["ingredients"] = ingredients
        if components:
            payload["components"] = components
        return payload

    def test_save_with_inline_new_recipe(self) -> None:
        """Parent recipe with inline new sub-recipe creates both recipes."""
        payload = self._create_payload(
            inline_children=[
                {
                    "name": "Roggedesem-starter",
                    "prep_time_hours": 24,
                    "ingredients": [
                        {
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "100",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "100",
                            "input_mode": "gram",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                },
            ],
        )

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertIn(response.status_code, (200, 201))
        data = json.loads(response.content)

        # Parent recipe created
        parent = Recipe.objects.get(pk=data["id"])
        self.assertEqual(parent.name, "Roggebrood")

        # Child recipe created
        child = Recipe.objects.get(tenant=self.tenant, name="Roggedesem-starter")
        self.assertEqual(child.prep_time_hours, 24)

        # RecipeComposition links them
        comp = RecipeComposition.objects.get(parent_recipe=parent)
        self.assertEqual(comp.child_recipe_id, child.id)
        self.assertEqual(comp.role, "voorbereiding")

        # Child has correct ingredients
        child_ings = list(child.recipe_ingredients.order_by("display_order"))
        self.assertEqual(len(child_ings), 2)
        self.assertEqual(child_ings[0].ingredient.name, "Roggemeel")
        # P1 (R11a): per regel het %, de batch zoals getypt.
        self.assertEqual(child_ings[0].percentage, Decimal("100"))
        self.assertEqual(child_ings[1].ingredient.name, "Water / H2O")
        self.assertEqual(child_ings[1].percentage, Decimal("100"))
        self.assertEqual(child.batch_g, Decimal("200"))

    def test_save_with_multiple_inline_recipes(self) -> None:
        """Multiple inline sub-recipes in one save."""
        payload = self._create_payload(
            inline_children=[
                {
                    "name": "Voordeeg",
                    "ingredients": [
                        {
                            "ingredient_name": "Tarwebloem",
                            "amount_grams": "200",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "200",
                            "input_mode": "gram",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                },
                {
                    "name": "Zuurdesem-starter",
                    "ingredients": [
                        {
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "50",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "50",
                            "input_mode": "gram",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                },
            ],
        )

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertIn(response.status_code, (200, 201))
        data = json.loads(response.content)

        parent = Recipe.objects.get(pk=data["id"])
        self.assertEqual(parent.components.count(), 2)

        child_names = set(parent.components.values_list("child_recipe__name", flat=True))
        self.assertEqual(child_names, {"Voordeeg", "Zuurdesem-starter"})

    def test_inline_recipe_ingredient_gets_category(self) -> None:
        """Ingredients in inline recipe get auto-guessed categories."""
        payload = self._create_payload(
            inline_children=[
                {
                    "name": "Poolish",
                    "ingredients": [
                        {
                            "ingredient_name": "Tarwebloem",
                            "amount_grams": "100",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        },
                    ],
                },
            ],
        )

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertIn(response.status_code, (200, 201))

        # Tarwebloem should have category 'bloem' (from guess or existing)
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.assertEqual(tarwebloem.category, "bloem")

    def test_save_with_nested_inline_recipes(self) -> None:
        """Deeply nested inline recipes: parent → child → grandchild."""
        payload = self._create_payload(
            inline_children=[
                {
                    "name": "Tarwevoordeeg",
                    "ingredients": [
                        {
                            "ingredient_name": "Tarwebloem",
                            "amount_grams": "200",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        },
                        {
                            "ingredient_name": "Water / H2O",
                            "amount_grams": "200",
                            "input_mode": "gram",
                            "is_flour": False,
                            "display_order": 1,
                        },
                    ],
                    "components": [
                        {
                            "role": "voorbereiding",
                            "is_main_dough_ingredient": True,
                            "display_order": 0,
                            "new_recipe": {
                                "name": "Desemstarter",
                                "ingredients": [
                                    {
                                        "ingredient_name": "Roggemeel",
                                        "amount_grams": "50",
                                        "input_mode": "gram",
                                        "is_flour": True,
                                        "display_order": 0,
                                    },
                                    {
                                        "ingredient_name": "Water / H2O",
                                        "amount_grams": "50",
                                        "input_mode": "gram",
                                        "is_flour": False,
                                        "display_order": 1,
                                    },
                                ],
                            },
                        },
                    ],
                },
            ],
        )

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertIn(response.status_code, (200, 201))
        data = json.loads(response.content)

        parent = Recipe.objects.get(pk=data["id"])
        # Parent has 1 direct child (Tarwevoordeeg)
        self.assertEqual(parent.components.count(), 1)
        comp = parent.components.first()
        assert comp is not None
        child = comp.child_recipe
        self.assertEqual(child.name, "Tarwevoordeeg")

        # Child has 1 grandchild (Desemstarter)
        self.assertEqual(child.components.count(), 1)
        grandchild_comp = child.components.first()
        assert grandchild_comp is not None
        grandchild = grandchild_comp.child_recipe
        self.assertEqual(grandchild.name, "Desemstarter")
        self.assertEqual(grandchild.recipe_ingredients.count(), 2)

    # --- COMMIT_2 tests: depth-cap, mixed-payload, cycle, assertNumQueries -----

    def _build_nested_inline(self, depth: int) -> dict[str, object]:
        """Bouw een new_recipe-dict met `depth` lagen geneste components.

        depth=1 = leaf (geen sub-components), depth=2 = leaf + 1 wrapper, etc.
        """
        leaf: dict[str, object] = {
            "name": f"Laag-{depth}",
            "ingredients": [
                {
                    "ingredient_name": "Tarwebloem",
                    "amount_grams": "100",
                    "input_mode": "gram",
                    "is_flour": True,
                    "display_order": 0,
                }
            ],
        }
        if depth <= 1:
            return leaf
        leaf["components"] = [
            {
                "role": "voorbereiding",
                "is_main_dough_ingredient": True,
                "display_order": 0,
                "new_recipe": self._build_nested_inline(depth - 1),
            }
        ]
        return leaf

    def test_save_mixed_existing_and_inline(self) -> None:
        """Edit-modus payload mengt bestaand child_recipe_id en nieuw inline."""
        # Bestaand subrecept dat we als child_recipe_id koppelen.
        from recipes.services.recipe_create import IngredientInput, create_recipe

        existing_sub = create_recipe(
            tenant=self.tenant,
            name="Bestaand Voordeeg",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("200"),
                    input_mode="gram",
                    is_flour=True,
                ),
            ],
        )

        payload = {
            "name": "Brood met mix",
            "production_loss": "2",
            "bake_loss": "2",
            "input_mode": "gram",
            "ingredients": [
                {
                    "ingredient_name": "Tarwebloem",
                    "amount_grams": "500",
                    "input_mode": "gram",
                    "is_flour": True,
                    "display_order": 0,
                }
            ],
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "child_recipe_id": existing_sub.id,
                },
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 1,
                    "new_recipe": {
                        "name": "Nieuw Inline Desem",
                        "ingredients": [
                            {
                                "ingredient_name": "Roggemeel",
                                "amount_grams": "100",
                                "input_mode": "gram",
                                "is_flour": True,
                                "display_order": 0,
                            }
                        ],
                    },
                },
            ],
        }

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertIn(response.status_code, (200, 201), response.content)
        data = json.loads(response.content)
        parent = Recipe.objects.get(pk=data["id"])
        comps = list(parent.components.order_by("display_order"))
        self.assertEqual(len(comps), 2)
        self.assertEqual(comps[0].child_recipe_id, existing_sub.id)
        self.assertEqual(comps[1].child_recipe.name, "Nieuw Inline Desem")

    def test_save_depth_6_raises_validation_error(self) -> None:
        """6 lagen geneste inline new_recipe wordt geweigerd door de serializer."""
        deep_child = self._build_nested_inline(6)
        payload = self._create_payload(inline_children=[deep_child])  # parent + 6 = 7 levels

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        body = json.loads(response.content)
        self.assertIn("te diep", body["error"].lower())

    def test_service_depth_6_raises_too_deep_error(self) -> None:
        """Service-laag fail-closed: directe aanroep met diepte 6 raise't."""
        from recipes.services.recipe_create import (
            ComponentInput,
            IngredientInput,
            NewRecipeData,
            RecipeNestingTooDeepError,
            create_recipe_with_components,
        )

        def _build_input(depth: int) -> ComponentInput:
            nrd = NewRecipeData(
                name=f"Laag-{depth}",
                ingredients=[
                    IngredientInput(
                        ingredient_name="Tarwebloem",
                        amount_grams=Decimal("100"),
                        input_mode="gram",
                        is_flour=True,
                    )
                ],
                components=None if depth <= 1 else [_build_input(depth - 1)],
            )
            return ComponentInput(
                new_recipe_data=nrd,
                role="voorbereiding",
                is_main_dough_ingredient=True,
                display_order=0,
            )

        deep = _build_input(6)
        with self.assertRaises(RecipeNestingTooDeepError):
            create_recipe_with_components(
                tenant=self.tenant,
                name="Te diep",
                ingredients=[
                    IngredientInput(
                        ingredient_name="Tarwebloem",
                        amount_grams=Decimal("500"),
                        input_mode="gram",
                        is_flour=True,
                    )
                ],
                components=[deep],
            )
        # Geen partial save: parent-record mag niet bestaan.
        self.assertFalse(Recipe.objects.filter(name="Te diep").exists())

    def test_save_direct_self_ref_raises_cycle(self) -> None:
        """Directe self-ref via child_recipe_id wordt door cycle-check gevangen."""
        from recipes.services.recipe_create import IngredientInput, create_recipe

        a = create_recipe(
            tenant=self.tenant,
            name="Recept A",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("100"),
                    input_mode="gram",
                    is_flour=True,
                )
            ],
        )
        payload = {
            "name": "Recept A (update)",
            "loaded_updated_at": a.updated_at.isoformat(),
            "input_mode": "gram",
            "ingredients": [
                {
                    "ingredient_name": "Tarwebloem",
                    "amount_grams": "200",
                    "input_mode": "gram",
                    "is_flour": True,
                    "display_order": 0,
                }
            ],
            "components": [
                {
                    "role": "voorbereiding",
                    "is_main_dough_ingredient": True,
                    "display_order": 0,
                    "child_recipe_id": a.id,
                }
            ],
        }
        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", kwargs={"recipe_id": a.id}),
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        body = json.loads(response.content)
        self.assertIn("itself", body["error"].lower())

    def test_save_3_layer_assertnumqueries(self) -> None:
        """Save van een 3-laag inline payload blijft onder een vast query-budget.

        Bovengrens conservatief op 60: parent + 2 nested + per-niveau diverse
        get_or_create + RecipeIngredient + RecipeComposition saves. Bij
        toekomstige N+1-regressies (bv. per-ingredient .save() in een loop)
        tikt deze test als eerste aan.
        """
        payload = self._create_payload(
            inline_children=[
                {
                    "name": "Voordeeg",
                    "ingredients": [
                        {
                            "ingredient_name": "Tarwebloem",
                            "amount_grams": "200",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        }
                    ],
                    "components": [
                        {
                            "role": "voorbereiding",
                            "is_main_dough_ingredient": True,
                            "display_order": 0,
                            "new_recipe": {
                                "name": "Desem",
                                "ingredients": [
                                    {
                                        "ingredient_name": "Roggemeel",
                                        "amount_grams": "50",
                                        "input_mode": "gram",
                                        "is_flour": True,
                                        "display_order": 0,
                                    }
                                ],
                            },
                        }
                    ],
                }
            ]
        )
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            response = self.client.post(
                reverse("recipes:api_recipe_create"),
                data=json.dumps(payload),
                content_type="application/json",
            )
        self.assertIn(response.status_code, (200, 201))
        # 8 dec 2026: 60 -> 125. Aanmaken via de vorm (R11a): drie recepten elk via de structuuropslag
        # van het scherm, vast ~20 per recept, per regel 2 in plaats van 3 (gemeten 118; geen N+1).
        self.assertLess(
            len(ctx.captured_queries),
            125,
            f"Query budget overschreden: {len(ctx.captured_queries)} queries voor 3-laag save",
        )

    def test_inline_recipe_tenant_isolation(self) -> None:
        """Inline recipe is created for the correct tenant."""
        payload = self._create_payload(
            inline_children=[
                {
                    "name": "Tenant Test Starter",
                    "ingredients": [
                        {
                            "ingredient_name": "Roggemeel",
                            "amount_grams": "100",
                            "input_mode": "gram",
                            "is_flour": True,
                            "display_order": 0,
                        },
                    ],
                },
            ],
        )

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )

        self.assertIn(response.status_code, (200, 201))

        child = Recipe.objects.get(name="Tenant Test Starter")
        self.assertEqual(child.tenant_id, self.tenant.id)
