"""Aanmaken van een ingrediënt neemt de gekozen categorie over.

De ingrediëntenpagina stuurt de gekozen categorie mee; die werd genegeerd, zodat een
meelmix of roggeschrot ("bloem" gekozen, geen "bloem" of "meel" in de naam) op "overig"
kwam en in een recept niet als meel meetelde (bakkerstest 5 dec 2026).
"""

from __future__ import annotations

import json
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from recipes.services.ingredient_crud import create_ingredient

URL = "/recipes/api/ingredients/create/"


class IngredientCreateCategorieTests(MadeFlowTestCase):
    def _post(self, body: dict[str, object]) -> tuple[int, dict[str, Any]]:
        resp = self.client.post(URL, data=json.dumps(body), content_type="application/json")
        return resp.status_code, resp.json()

    def test_gekozen_categorie_bloem_wint_van_de_naam(self) -> None:
        status, data = self._post({"name": "Meergranenmix donker", "category": "bloem"})
        self.assertEqual(status, 201)
        self.assertEqual(data["category"], "bloem")
        self.assertEqual(Ingredient.objects.get(pk=data["id"]).category, "bloem")

    def test_zonder_categorie_raadt_de_naam(self) -> None:
        status, data = self._post({"name": "Kamutmeel"})
        self.assertEqual(status, 201)
        self.assertEqual(data["category"], "bloem")

    def test_standaard_overig_laat_de_naam_raden(self) -> None:
        """Het formulier staat standaard op 'overig'; dan blijft de naam leidend."""
        status, data = self._post({"name": "Emmerbloem", "category": "overig"})
        self.assertEqual(status, 201)
        self.assertEqual(data["category"], "bloem")

    def test_onbekende_categorie_geeft_400(self) -> None:
        status, _ = self._post({"name": "Roggeschrot", "category": "onzin"})
        self.assertEqual(status, 400)

    def test_service_zonder_categorie_ongewijzigd(self) -> None:
        ingredient, _ = create_ingredient(self.tenant, "Roggeschrot grof")
        self.assertEqual(ingredient.category, "overig")

    def test_service_met_categorie(self) -> None:
        ingredient, _ = create_ingredient(self.tenant, "Roggeschrot middel", category="bloem")
        self.assertEqual(ingredient.category, "bloem")
