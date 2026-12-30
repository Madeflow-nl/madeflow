"""Stale-write-guard op structure-update (COMMIT_9, ADR-0002 twee lagen).

Buitendeur: serializer eist ``loaded_updated_at`` (400 bij afwezig) en de
view weigert met 409 als het recept intussen is gewijzigd. Vangnet: de
service weigert fail-closed voor callers die de buitendeur overslaan.
Weigeren + herladen is de scope; geen merge-strategie.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeIngredient
from recipes.services.recipe_create import IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure


def _payload(loaded_updated_at: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "Guard Brood",
        "input_mode": "gram",
        "ingredients": [
            {
                "ingredient_name": "Bloem G",
                "amount_grams": "1000",
                "input_mode": "gram",
                "is_flour": True,
                "display_order": 0,
            }
        ],
    }
    if loaded_updated_at is not None:
        payload["loaded_updated_at"] = loaded_updated_at
    return payload


class StaleGuardBuitendeurTests(MadeFlowTestCase):
    """Buitendeur: serializer + 409 in de view."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Guard Brood", input_mode="gram"
        )
        self.url = f"/recipes/api/recipes/{self.recipe.id}/structure-update/"

    def test_zonder_loaded_updated_at_geweigerd_fail_closed(self) -> None:
        response = self.client.post(self.url, _payload(), content_type="application/json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("stale-write-guard", response.json()["error"])
        self.assertFalse(RecipeIngredient.objects.filter(recipe=self.recipe).exists())

    def test_verouderde_stand_geeft_409_zonder_partiele_schrijf(self) -> None:
        stale = (self.recipe.updated_at - timedelta(minutes=5)).isoformat()

        response = self.client.post(self.url, _payload(stale), content_type="application/json")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "stale_write")
        self.assertIn("herlaad", response.json()["error"])
        self.assertFalse(RecipeIngredient.objects.filter(recipe=self.recipe).exists())

    def test_actuele_stand_slaat_gewoon_op(self) -> None:
        response = self.client.post(
            self.url,
            _payload(self.recipe.updated_at.isoformat()),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(RecipeIngredient.objects.filter(recipe=self.recipe).exists())

    def test_detail_antwoord_draagt_updated_at(self) -> None:
        detail = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/").json()
        self.assertEqual(detail["updated_at"], self.recipe.updated_at.isoformat())


class StaleGuardVangnetTests(MadeFlowTestCase):
    """Service-vangnet: omzeilers van de buitendeur worden ook geweigerd."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Guard Service", input_mode="gram"
        )
        self.inputs = [
            IngredientInput(
                ingredient_name="Bloem G",
                amount_grams=None,
                percentage=None,
                input_mode="gram",
                is_flour=True,
            )
        ]

    def test_zonder_loaded_updated_at_weigert_het_vangnet(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            update_recipe_structure(
                recipe=self.recipe,
                tenant=self.tenant,
                name="Guard Service",
                ingredient_inputs=self.inputs,
                input_mode="gram",
            )
        self.assertIn("fail-closed", str(ctx.exception))

    def test_verouderde_stand_weigert_het_vangnet(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            update_recipe_structure(
                recipe=self.recipe,
                tenant=self.tenant,
                name="Guard Service",
                ingredient_inputs=self.inputs,
                input_mode="gram",
                loaded_updated_at=self.recipe.updated_at - timedelta(minutes=5),
            )
        self.assertIn("herlaad", str(ctx.exception))

    def test_actuele_stand_passeert_het_vangnet(self) -> None:
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            name="Guard Service",
            ingredient_inputs=self.inputs,
            input_mode="gram",
            loaded_updated_at=self.recipe.updated_at,
        )
        self.recipe.refresh_from_db()
        self.assertEqual(self.recipe.name, "Guard Service")
