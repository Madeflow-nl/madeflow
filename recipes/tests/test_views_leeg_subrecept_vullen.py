"""Een net aangemaakt, leeg subrecept meteen vullen en opslaan (Ruben, 4 dec 2026).

Het scherm zet zo'n subrecept niet meer op slot tot het opslaan: de vulling komt in het
subrecept zelf in plaats van in het hoofddeeg. Dan gaan de koppeling en de regels van het
subrecept in één opslag mee; dat moet zowel in het recept als in een proef goed landen.
"""

from __future__ import annotations

import json
from typing import Any

from django.urls import reverse

from recipes.models import Recipe, RecipeComposition
from recipes.tests import test_views_recept_proef as proeftests
from recipes.tests.test_services_recept_versie import VersieBasis

VULLING = [
    {"ingredient_name": "Rietsuiker", "amount_grams": "1200.00", "display_order": 0},
    {"ingredient_name": "Kaneel", "amount_grams": "200.00", "display_order": 1},
]


class LeegSubreceptVullenTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        r = self.client.post(
            "/recipes/api/recipes/create/",
            json.dumps({"name": "V-kaneelvulling", "input_mode": "pct", "leeg_subrecept": True}),
            content_type="application/json",
        )
        self.assertIn(r.status_code, (200, 201), r.content)
        self.vulling = Recipe.objects.get(pk=r.json()["id"])

    def _structuur(self) -> dict[str, Any]:
        structuur = proeftests.ProefApiTests._structuur(self, "70")  # type: ignore[arg-type]
        structuur["components"].append(
            {"child_recipe_id": self.vulling.pk, "role": "voorbereiding", "amount_grams": "1400"}
        )
        structuur["modified_child_recipes"] = [
            {"recipe_id": self.vulling.pk, "ingredients": VULLING}
        ]
        return structuur

    def test_in_het_recept_landt_de_vulling_in_het_subrecept(self) -> None:
        body = self._structuur() | {"loaded_updated_at": self.brood.updated_at.isoformat()}
        r = self.client.post(
            f"/recipes/api/recipes/{self.brood.pk}/structure-update/",
            json.dumps(body),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        namen = sorted(self.vulling.recipe_ingredients.values_list("ingredient__name", flat=True))
        self.assertEqual(namen, ["Kaneel", "Rietsuiker"])
        self.assertNotIn(
            "Kaneel", self.brood.recipe_ingredients.values_list("ingredient__name", flat=True)
        )
        koppel = RecipeComposition.objects.get(parent_recipe=self.brood, child_recipe=self.vulling)
        # V-sub (R6e, P1): het getypte gewicht wordt een percentage van het meel, zonder gram.
        self.assertIsNone(koppel.amount_grams)
        self.assertIsNotNone(koppel.percentage)

    def _post(self, naam: str, args: list[int], body: dict[str, Any]) -> Any:
        return self.client.post(
            reverse(f"recipes:{naam}", args=args), json.dumps(body), content_type="application/json"
        )

    def test_in_een_proef_landt_de_vulling_in_het_subrecept_van_de_proef(self) -> None:
        proef = self._post("api_proef_maken", [self.brood.pk], {"naam": "vk"}).json()
        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {"structuur": self._structuur(), "geladen_bijgewerkt": proef["bijgewerkt"]},
        )
        self.assertEqual(r.status_code, 200, r.content)
        detail = self.client.get(
            reverse("recipes:api_recipe_detail", args=[self.brood.pk]) + f"?versie={proef['id']}"
        ).json()
        kind = [c for c in detail["components"] if c["child_recipe_id"] == self.vulling.pk][0]
        self.assertEqual(sorted(i["name"] for i in kind["ingredients"]), ["Kaneel", "Rietsuiker"])
        self.assertIsNotNone(kind["percentage"])  # V-sub (R6e, P1)
        # Het recept zelf is niet geraakt: de vulling bestaat alleen in de proef.
        self.assertFalse(self.vulling.recipe_ingredients.exists())
