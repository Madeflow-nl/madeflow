"""Tests for recipe API endpoints with basisdeeg compositions."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)


def _met_guard(payload: dict[str, Any], recipe_id: int) -> dict[str, Any]:
    """De stale-write-guard die structure-update vraagt (het oude ``update/`` is weg, COMMIT_15)."""
    from recipes.models import Recipe

    return {**payload, "loaded_updated_at": Recipe.objects.get(pk=recipe_id).updated_at.isoformat()}


class BasisdeegApiTests(MadeFlowTestCase):
    """Tests for recipe API endpoints with basisdeeg compositions."""

    def setUp(self) -> None:
        super().setUp()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")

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
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        # Wrapper recipe
        self.wrapper = Recipe.objects.create(
            tenant=self.tenant,
            name="Wrapper Brood",
            final_weight=Decimal("900"),
        )
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )

    def test_detail_api_returns_basisdeeg_role(self) -> None:
        """GET detail API returns component with role='basisdeeg'."""
        response = self.client.get(
            reverse("recipes:api_recipe_detail", args=[self.wrapper.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()

        # Should have components with basisdeeg role
        self.assertEqual(len(data["components"]), 1)
        comp = data["components"][0]
        self.assertEqual(comp["role"], "basisdeeg")
        self.assertEqual(comp["child_recipe_id"], self.spelt_deeg.id)
        self.assertEqual(comp["child_recipe_name"], "Spelt Volkoren Deeg")

    def test_usage_api_shows_wrapper_recipes(self) -> None:
        """GET usage API for basisdeeg shows wrapper recipes."""
        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[self.spelt_deeg.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["count"], 1)
        self.assertEqual(data["recipes"][0]["id"], self.wrapper.id)
        self.assertEqual(data["recipes"][0]["name"], "Wrapper Brood")

    def test_save_basisdeeg_afwerking_roundtrip(self) -> None:
        """Save basisdeeg + afwerking via API, reload, verify roles intact."""
        zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        # Afwerking recipe (soaker)
        soaker = Recipe.objects.create(
            tenant=self.tenant, name="Soaker", final_weight=Decimal("200")
        )
        RecipeIngredient.objects.create(
            recipe=soaker,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=soaker,
            ingredient=zout,
            percentage=Decimal("50"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        # Save wrapper with basisdeeg + afwerking (mimics wizard payload)
        payload = {
            "name": "Wrapper Met Afwerking",
            "components": [
                {
                    "child_recipe_id": self.spelt_deeg.id,
                    "role": "basisdeeg",
                    "is_main_dough_ingredient": False,
                    "display_order": 0,
                    # Als rest, zoals het scherm (een vast percentage op het basisdeeg weigert
                    # sinds 9 dec, de productowner "1a").
                },
                {
                    "child_recipe_id": soaker.id,
                    "role": "afwerking",
                    "is_main_dough_ingredient": False,
                    "display_order": 1,
                    "percentage": "10",
                },
            ],
        }

        create_resp = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(create_resp.status_code, 201)
        recipe_id = create_resp.json()["id"]

        # Reload via detail API (same endpoint the wizard uses)
        detail_resp = self.client.get(
            reverse("recipes:api_recipe_detail", args=[recipe_id]),
        )
        self.assertEqual(detail_resp.status_code, 200)
        data = detail_resp.json()

        # BUG FIX: basisdeeg must come back with role='basisdeeg', NOT as afwerking
        self.assertEqual(len(data["components"]), 2)
        roles = {c["role"] for c in data["components"]}
        self.assertIn("basisdeeg", roles, "basisdeeg role must survive roundtrip")
        self.assertIn("afwerking", roles, "afwerking role must survive roundtrip")

        basisdeeg_comp = next(c for c in data["components"] if c["role"] == "basisdeeg")
        afwerking_comp = next(c for c in data["components"] if c["role"] == "afwerking")

        # Basisdeeg links to spelt deeg
        self.assertEqual(basisdeeg_comp["child_recipe_id"], self.spelt_deeg.id)
        self.assertEqual(basisdeeg_comp["child_recipe_name"], "Spelt Volkoren Deeg")

        # Afwerking links to soaker
        self.assertEqual(afwerking_comp["child_recipe_id"], soaker.id)
        self.assertEqual(afwerking_comp["child_recipe_name"], "Soaker")

        # Afwerking has its own ingredients
        self.assertEqual(len(afwerking_comp["ingredients"]), 2)
        ing_names = {i["name"] for i in afwerking_comp["ingredients"]}
        self.assertIn("Zout", ing_names)

    def test_update_basisdeeg_afwerking_preserves_roles(self) -> None:
        """Update a wrapper recipe, verify basisdeeg + afwerking roles preserved."""
        soaker = Recipe.objects.create(
            tenant=self.tenant, name="Soaker", final_weight=Decimal("200")
        )
        RecipeIngredient.objects.create(
            recipe=soaker,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )

        # Add afwerking to existing wrapper
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("10"),
            display_order=1,
        )
        # Update basisdeeg percentage
        self.wrapper.components.filter(role="basisdeeg").update(percentage=Decimal("90"))

        # Update via API (mimics wizard save)
        update_payload = {
            "name": "Wrapper Brood Updated",
            "final_weight": "900",
            "components": [
                {
                    "child_recipe_id": self.spelt_deeg.id,
                    "role": "basisdeeg",
                    "is_main_dough_ingredient": False,
                    "display_order": 0,
                    "percentage": "85",
                },
                {
                    "child_recipe_id": soaker.id,
                    "role": "afwerking",
                    "is_main_dough_ingredient": False,
                    "display_order": 1,
                    "percentage": "15",
                },
            ],
        }

        update_resp = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[self.wrapper.id]),
            data=json.dumps(_met_guard(update_payload, self.wrapper.id)),
            content_type="application/json",
        )
        self.assertEqual(update_resp.status_code, 200)

        # Reload and verify
        detail_resp = self.client.get(
            reverse("recipes:api_recipe_detail", args=[self.wrapper.id]),
        )
        data = detail_resp.json()

        roles = {c["role"] for c in data["components"]}
        self.assertIn("basisdeeg", roles)
        self.assertIn("afwerking", roles)

        # R7c vorm 3: percentages zonder eigen meel worden een gramdeeg met de grammen van het
        # scherm; de verhouding 85 : 15 blijft.
        gram = {c["role"]: float(c["amount_grams"]) for c in data["components"]}
        self.assertAlmostEqual(gram["basisdeeg"] / sum(gram.values()), 0.85, places=3)
