"""Nooit een deeg zonder rekenwijze aanmaken (productowner 9 dec 2026, "1a"; onderzoek "niet eenduidig").

Bij een bestaand recept en in een proef weigert opslaan een deeg met percentages zonder meel. Bij
aanmaken viel dezelfde invoer terug op de oude rij-aanmaak en kreeg het recept geen rekenwijze
(ne9-hernoem, ne9-weg op de demo; ronde4-bolletje per ongeluk in een klikproef): een meelregel in
grammen weggehaald of overgetypt, en het oude "% van bloem" bleef op de andere regels staan.

Nu: hebben alle regels en koppels grammen, dan is het een gramdeeg (het percentage is een
overblijfsel van het scherm). Anders weigert aanmaken met dezelfde melding als opslaan.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe

URL = "/recipes/api/recipes/create/"


class AanmakenEenduidigTests(MadeFlowTestCase):
    def _post(self, naam: str, ingredients: list[dict[str, Any]], **extra: Any) -> Any:
        body = {
            "name": naam,
            "input_mode": "gram",
            "ingredients": ingredients,
            "components": [],
            **extra,
        }
        return self.client.post(URL, data=json.dumps(body), content_type="application/json")

    def test_ne9_hernoem_meel_overgetypt_wordt_een_gramdeeg(self) -> None:
        antwoord = self._post(
            "ne9-hernoem",
            [
                {"ingredient_name": "Suiker", "percentage": "100", "amount_grams": "1000"},
                {"ingredient_name": "Water", "percentage": "65", "amount_grams": "650"},
            ],
        )
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        recept = Recipe.objects.get(pk=antwoord.json()["id"])
        self.assertEqual(recept.rekenwijze, "gram")
        grammen = {
            r.ingredient.name: r.amount_grams
            for r in recept.recipe_ingredients.select_related("ingredient")
        }
        self.assertEqual(grammen, {"Suiker": Decimal("1000"), "Water": Decimal("650")})

    def test_ne9_weg_meel_weggehaald_wordt_een_gramdeeg(self) -> None:
        antwoord = self._post(
            "ne9-weg", [{"ingredient_name": "Water", "percentage": "65", "amount_grams": "650"}]
        )
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        recept = Recipe.objects.get(pk=antwoord.json()["id"])
        self.assertEqual(recept.rekenwijze, "gram")
        self.assertEqual(recept.recipe_ingredients.get().amount_grams, Decimal("650"))

    def test_percentages_zonder_meel_en_zonder_grammen_weigert(self) -> None:
        antwoord = self._post("ne9-zonder", [{"ingredient_name": "Water", "percentage": "65"}])
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertIn("meel", antwoord.json()["error"])
        self.assertFalse(Recipe.objects.filter(name="ne9-zonder").exists())


class VariantAanmakenEenduidigTests(MadeFlowTestCase):
    """De kale aanmaak-API met een basisdeeg nam altijd de oude rij-aanmaak: basisdeeg + een eigen
    regel in gram (V33) of + een vast koppel (V35) kregen geen rekenwijze. Nu weigert dat; een
    variant met extra's in procenten wordt gewoon gemaakt."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.models import Ingredient, RecipeIngredient
        from recipes.services.calc.batch_vullen import vul_batch_g
        from recipes.services.calc.rekenwijze import leg_rekenwijze_vast

        self.basis = Recipe.objects.create(tenant=self.tenant, name="Blond", input_mode="pct")
        for naam, pct, meel in (("Tarwebloem", "100", True), ("Water", "65", False)):
            RecipeIngredient.objects.create(
                recipe=self.basis,
                ingredient=Ingredient.objects.get_or_create(tenant=self.tenant, name=naam)[0],
                percentage=Decimal(pct),
                is_flour=meel,
            )
        Recipe.objects.filter(pk=self.basis.pk).update(batch_g=Decimal("1650"))
        leg_rekenwijze_vast(self.basis)
        vul_batch_g(self.basis)

    def _post(self, naam: str, ingredients: list[dict[str, Any]]) -> Any:
        body = {
            "name": naam,
            "input_mode": "pct",
            "ingredients": ingredients,
            "components": [{"child_recipe_id": self.basis.pk, "role": "basisdeeg"}],
        }
        return self.client.post(URL, data=json.dumps(body), content_type="application/json")

    def test_basisdeeg_met_eigen_gramregel_weigert(self) -> None:
        antwoord = self._post("V33 olijf", [{"ingredient_name": "Olijven", "amount_grams": "250"}])
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertIn("meel", antwoord.json()["error"])
        self.assertFalse(Recipe.objects.filter(name="V33 olijf").exists())

    def test_basisdeeg_met_extra_in_procent_wordt_gemaakt(self) -> None:
        antwoord = self._post("V31 rozijn", [{"ingredient_name": "Rozijnen", "percentage": "25"}])
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        self.assertTrue(Recipe.objects.get(pk=antwoord.json()["id"]).rekenwijze)


class NieuwSubreceptInNieuwReceptTests(MadeFlowTestCase):
    """Bijvangst onderzoek "niet eenduidig" (productowner 9 dec "1a"): in een nieuw recept werd een regel
    die je typte in een net aangemaakt subrecept niet bewaard (ne9-soaker2 bleef leeg): aanmaken
    stuurde de gewijzigde subrecepten niet mee, opslaan van een bestaand recept wel."""

    def test_regel_in_een_nieuw_subrecept_wordt_bewaard(self) -> None:
        soaker = self.client.post(
            URL,
            data=json.dumps({"name": "ne9-soaker2", "leeg_subrecept": True}),
            content_type="application/json",
        )
        self.assertEqual(soaker.status_code, 201, soaker.content)
        soaker_id = soaker.json()["id"]
        body = {
            "name": "ne9-brood-soaker2",
            "input_mode": "gram",
            "ingredients": [
                {"ingredient_name": "Tarwebloem", "amount_grams": "1000", "is_flour": True},
                {"ingredient_name": "Water", "amount_grams": "650"},
            ],
            "components": [
                {"child_recipe_id": soaker_id, "role": "voorbereiding", "amount_grams": "200"}
            ],
            "modified_child_recipes": [
                {
                    "recipe_id": soaker_id,
                    "ingredients": [
                        {
                            "ingredient_name": "Zonnebloempitten",
                            "amount_grams": "200",
                            "display_order": 0,
                        }
                    ],
                }
            ],
        }
        antwoord = self.client.post(URL, data=json.dumps(body), content_type="application/json")
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        regels = Recipe.objects.get(pk=soaker_id).recipe_ingredients.select_related("ingredient")
        self.assertEqual(
            [(r.ingredient.name, r.amount_grams) for r in regels],
            [("Zonnebloempitten", Decimal("200"))],
        )


class AanmaakAntwoordBatchTests(MadeFlowTestCase):
    """Het antwoord van de aanmaak-API geeft de batch op 0,01 g, zoals de andere uitgangen (bewaard
    op 0,0001 g sinds migratie 0054; de productowner 9 dec "1a"). Het gaf "65.0000"."""

    def test_batch_g_naar_buiten_op_0_01_g(self) -> None:
        body = {
            "name": "Batchantwoord",
            "input_mode": "gram",
            "ingredients": [{"ingredient_name": "Water", "amount_grams": "65"}],
            "components": [],
        }
        antwoord = self.client.post(URL, data=json.dumps(body), content_type="application/json")
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        self.assertEqual(antwoord.json()["batch_g"], "65.00")
