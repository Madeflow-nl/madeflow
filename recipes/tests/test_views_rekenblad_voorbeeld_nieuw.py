"""Het voorbeeld-endpoint van een nieuw recept: rekenen zonder iets aan te maken (ADR-0027)."""

from __future__ import annotations

import json
from typing import Any

from core.demo_schrijven import demo_schrijven_toegestaan
from core.test_base import TwoTenantTestCase
from recipes.models import Recipe

URL = "/recipes/api/recipes/rekenblad/voorbeeld/"


def body(**extra: Any) -> dict[str, Any]:
    return {
        "name": "Nieuw volkoren",
        "input_mode": "pct",
        "default_quantity": 10,
        "ingredients": [
            # R16e: geen stuksgewicht meer; de getypte grammen zijn de batch.
            {
                "ingredient_name": "Volkorenmeel",
                "percentage": "100",
                "amount_grams": "1000",
                "is_flour": True,
            },
            {"ingredient_name": "Water", "percentage": "72", "amount_grams": "720"},
        ],
        "components": [],
        **extra,
    }


class VoorbeeldNieuwViewTests(TwoTenantTestCase):
    def _post(self, data: Any, client: Any = None) -> Any:
        return (client or self.client).post(
            URL, data=json.dumps(data), content_type="application/json"
        )

    def test_rekent_en_maakt_niets_aan(self) -> None:
        voor = Recipe.objects.count()
        resp = self._post(body())
        self.assertEqual(resp.status_code, 200, resp.content)
        blad = resp.json()
        self.assertEqual(Recipe.objects.count(), voor)
        regels = next(iter(blad["regels"].values()))
        water = [r for r in regels if r["naam"] == "Water"][0]
        meel = [r for r in regels if r["naam"] == "Volkorenmeel"][0]
        self.assertAlmostEqual(water["gram"] / meel["gram"], 0.72, places=3)
        self.assertIn("uitkomst", blad)

    def test_fout_geeft_de_melding_van_aanmaken(self) -> None:
        resp = self._post(body(name=" "))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())
        resp = self._post(
            body(ingredients=[{"ingredient_name": "Meel", "percentage": "50", "is_flour": True}])
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_ongeldige_json_alleen_post_en_inloggen(self) -> None:
        self.assertEqual(
            self.client.post(URL, data="{", content_type="application/json").status_code, 400
        )
        self.assertEqual(self.client.get(URL).status_code, 405)
        self.client.logout()
        self.assertEqual(self._post(body()).status_code, 302)

    def test_andere_bakkerij_ziet_eigen_subrecept_niet(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd deeg")
        resp = self._post(body(components=[{"child_recipe_id": vreemd.pk, "percentage": "20"}]))
        self.assertEqual(resp.status_code, 400)

    def test_demo_laat_het_voorbeeld_door(self) -> None:
        stad = "bakery_backoffice.urls"
        self.assertTrue(demo_schrijven_toegestaan(stad, URL))
        self.assertFalse(demo_schrijven_toegestaan(stad, "/recipes/api/recipes/create/"))
