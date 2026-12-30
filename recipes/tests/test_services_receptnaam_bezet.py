"""Een receptnaam die al bestaat geeft een nette melding, geen 500.

Filmopname 7 dec 2026: "Gewelde rozijnen" bestond al (gearchiveerd); aanmaken gaf een 500
(UniqueViolation) en hernoemen meldde "Dit subrecept is al gekoppeld".
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient

URL = "/recipes/api/recipes/create/"


class ReceptnaamBezetTests(MadeFlowTestCase):
    def _payload(self, naam: str) -> dict[str, Any]:
        return {
            "name": naam,
            "input_mode": "gram",
            "ingredients": [
                {
                    "ingredient_name": "Rozijnen",
                    "amount_grams": "1000",
                    "percentage": "100",
                    "is_flour": True,
                },
            ],
            "components": [],
        }

    def _post(self, url: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        resp = self.client.post(url, data=json.dumps(body), content_type="application/json")
        return resp.status_code, resp.json()

    def test_naam_van_gearchiveerd_recept(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Gewelde rozijnen", is_active=False)
        status, data = self._post(URL, self._payload("Gewelde rozijnen"))
        self.assertEqual(status, 400, data)
        self.assertIn("archief", data["error"])
        self.assertNotIn("[", data["error"])

    def test_naam_van_actief_recept(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Desembrood")
        status, data = self._post(URL, self._payload("Desembrood"))
        self.assertEqual(status, 400, data)
        self.assertIn("Er is al een recept met de naam 'Desembrood'", data["error"])

    def test_hernoemen_naar_bestaande_naam(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Gewelde rozijnen", is_active=False)
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Rozijnen geweld", input_mode="gram"
        )
        rozijnen = Ingredient.objects.create(tenant=self.tenant, name="Rozijnen")
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=rozijnen,
            amount_grams=Decimal("1000"),
            is_flour=True,
            display_order=0,
        )
        status, data = self._post(
            f"/recipes/api/recipes/{recept.pk}/structure-update/",
            {
                "name": "Gewelde rozijnen",
                "loaded_updated_at": recept.updated_at.isoformat(),
                "input_mode": "gram",
                "ingredients": [
                    {"ingredient_name": "Rozijnen", "amount_grams": "1000", "is_flour": True}
                ],
            },
        )
        self.assertEqual(status, 400, data)
        self.assertIn("archief", data["error"])
        recept.refresh_from_db()
        self.assertEqual(recept.name, "Rozijnen geweld")

    def test_eigen_naam_houden_mag(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Rozijnen geweld", input_mode="gram"
        )
        rozijnen = Ingredient.objects.create(tenant=self.tenant, name="Rozijnen")
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=rozijnen,
            amount_grams=Decimal("1000"),
            is_flour=True,
            display_order=0,
        )
        status, data = self._post(
            f"/recipes/api/recipes/{recept.pk}/structure-update/",
            {
                "name": "Rozijnen geweld",
                "loaded_updated_at": recept.updated_at.isoformat(),
                "input_mode": "gram",
                "ingredients": [
                    {"ingredient_name": "Rozijnen", "amount_grams": "1000", "is_flour": True}
                ],
            },
        )
        self.assertEqual(status, 200, data)

    def test_controleer_naam_vrij_direct(self) -> None:
        from django.core.exceptions import ValidationError

        from recipes.services.recipe_create import controleer_naam_vrij

        eigen = Recipe.objects.create(tenant=self.tenant, name="Desembrood")
        controleer_naam_vrij(self.tenant, "Speltbrood")
        controleer_naam_vrij(self.tenant, "Desembrood", behalve_pk=eigen.pk)
        with self.assertRaises(ValidationError):
            controleer_naam_vrij(self.tenant, "Desembrood")
