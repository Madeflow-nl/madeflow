"""Een net gekozen subrecept zonder getal van de bakker wordt niet opgeslagen (koude blik 8 dec 2026,
punt 1).

Het receptscherm toont een gekozen subrecept meteen met zijn eigen regels; de oude invoer stuurde de
som daarvan als koppelgewicht (Poolish 500 + 500 + 1 g = 1001 g) en de servergrens "Geef X eerst een
gewicht" greep niet in. Het scherm zegt nu met ``gewicht_getypt`` of het getal van de bakker komt;
False weigert een nieuw koppel, ook met een getal. Zonder de markering (import, agent, kale API)
geldt de oude regel.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.tests.test_services_pas_toe_opslaan import OpslaanBasis

TEKST = "Geef V-poolish eerst een gewicht en sla dan op."


class KoppelGewichtGetyptTests(OpslaanBasis):
    def setUp(self) -> None:
        super().setUp()
        self.poolish = Recipe.objects.create(tenant=self.tenant, name="V-poolish")
        gist = Ingredient.objects.create(tenant=self.tenant, name="V-gist", category="overig")
        for i, (ing, gram) in enumerate(((self.bloem, "500"), (self.water, "500"), (gist, "1"))):
            RecipeIngredient.objects.create(
                recipe=self.poolish,
                ingredient=ing,
                amount_grams=Decimal(gram),
                is_flour=ing == self.bloem,
                display_order=i,
            )

    def _met_poolish(self, **koppel: Any) -> dict[str, Any]:
        structuur = self._structuur()
        structuur["components"].append(
            {"child_recipe_id": self.poolish.pk, "role": "voorbereiding", **koppel}
        )
        return {"structuur": structuur}

    def _gekoppeld(self) -> bool:
        return self.brood.components.filter(child_recipe=self.poolish).exists()

    def test_nieuw_koppel_met_verzonnen_gewicht_weigert(self) -> None:
        antwoord = self._post(self._met_poolish(amount_grams="1001", gewicht_getypt=False))
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertEqual(antwoord.json()["error"], TEKST)
        self.assertFalse(self._gekoppeld())

    def test_nieuw_koppel_met_verzonnen_percentage_weigert(self) -> None:
        antwoord = self._post(self._met_poolish(percentage="200.2", gewicht_getypt=False))
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertEqual(antwoord.json()["error"], TEKST)

    def test_nieuw_koppel_zonder_getal_weigert(self) -> None:
        antwoord = self._post(self._met_poolish(gewicht_getypt=False))
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertEqual(antwoord.json()["error"], TEKST)

    def test_nieuw_koppel_met_getypt_gewicht_slaagt(self) -> None:
        antwoord = self._post(self._met_poolish(amount_grams="300", gewicht_getypt=True))
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        koppel = self.brood.components.get(child_recipe=self.poolish)
        # Een %-recept bewaart het koppel als aandeel van het meel.
        self.assertIsNotNone(koppel.percentage)

    def test_zonder_markering_geldt_de_oude_regel(self) -> None:
        """Import, agent en kale API sturen geen markering: een getal is genoeg."""
        antwoord = self._post(self._met_poolish(amount_grams="300"))
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertTrue(self._gekoppeld())

    def test_bestaand_koppel_met_markering_false_blijft(self) -> None:
        """Alleen een nieuw koppel telt: wat al gekoppeld is, gaat terug zoals het stond."""
        structuur = self._structuur()
        structuur["components"][0]["gewicht_getypt"] = False
        antwoord = self._post({"structuur": structuur})
        self.assertEqual(antwoord.status_code, 200, antwoord.content)

    def test_aanmaken_met_verzonnen_gewicht_weigert(self) -> None:
        body = {
            "name": "V-nieuw brood",
            "input_mode": "gram",
            "ingredients": [
                {"ingredient_name": "V-bloem", "amount_grams": "1000", "is_flour": True},
                {"ingredient_name": "V-water", "amount_grams": "700"},
            ],
            "components": [
                {
                    "child_recipe_id": self.poolish.pk,
                    "role": "voorbereiding",
                    "amount_grams": "1001",
                    "gewicht_getypt": False,
                }
            ],
        }
        antwoord = self.client.post(
            "/recipes/api/recipes/create/", json.dumps(body), content_type="application/json"
        )
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertEqual(antwoord.json()["error"], TEKST)
        self.assertFalse(Recipe.objects.filter(name="V-nieuw brood").exists())
