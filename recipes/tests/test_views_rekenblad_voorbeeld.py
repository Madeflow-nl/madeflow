"""Het voorbeeld-endpoint: rekenen met de wijzigingen van het scherm, zonder op te slaan."""

from __future__ import annotations

import json
from typing import Any

from core.demo_schrijven import demo_schrijven_toegestaan
from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.vormen import bouw_vormen


def url(recept: Recipe) -> str:
    return f"/recipes/api/recipes/{recept.pk}/rekenblad/voorbeeld/"


class RekenbladVoorbeeldViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def _structuur(self, recept: Recipe, water_pct: str) -> dict[str, Any]:
        detail = self.client.get(f"/recipes/api/recipes/{recept.pk}/").json()
        regels = []
        for r in detail["ingredients"]:
            naam = r.get("ingredient_name") or r.get("name")
            water = naam == "Water"
            regels.append(
                {
                    "ingredient_name": naam,
                    "percentage": water_pct if water else r.get("percentage"),
                    "amount_grams": None if water else r.get("amount_grams"),
                    "is_flour": r.get("is_flour", False),
                }
            )
        return {
            "name": recept.name,
            "ingredients": regels,
            "input_mode": "pct",
            "loaded_updated_at": detail["updated_at"],
        }

    def _post(self, recept: Recipe, body: Any, client: Any = None) -> Any:
        return (client or self.client).post(
            url(recept), data=json.dumps(body), content_type="application/json"
        )

    def test_rekent_met_de_wijziging_en_slaat_niets_op(self) -> None:
        recept = self.vormen["01_pct"]
        voor = staat(recept)
        opgeslagen = self.client.get(f"/recipes/api/recipes/{recept.pk}/rekenblad/").json()
        resp = self._post(recept, {"structuur": self._structuur(recept, "80")})
        self.assertEqual(resp.status_code, 200, resp.content)
        blad = resp.json()
        water = [r for r in blad["regels"][f"0/{recept.pk}"] if r["naam"] == "Water"][0]
        self.assertAlmostEqual(water["percentage"], 80.0)
        self.assertNotEqual(blad["batch"], 0)
        oud_water = [r for r in opgeslagen["regels"][f"0/{recept.pk}"] if r["naam"] == "Water"][0]
        self.assertNotEqual(water["gram"], oud_water["gram"])
        self.assertEqual(staat(Recipe.objects.get(pk=recept.pk)), voor)
        # Het scherm koppelt de getallen op de regel-sleutel: die overleeft het voorbeeld.
        sleutels = sorted(r["regel_id"] for r in opgeslagen["regels"][f"0/{recept.pk}"])
        self.assertEqual(sorted(r["regel_id"] for r in blad["regels"][f"0/{recept.pk}"]), sleutels)

    def test_zonder_wijziging_het_opgeslagen_rekenblad(self) -> None:
        recept = self.vormen["10_voordeeg_pct_hoofd"]
        opgeslagen = self.client.get(f"/recipes/api/recipes/{recept.pk}/rekenblad/").json()
        blad = self._post(recept, {}).json()
        self.assertEqual(blad["regels"], opgeslagen["regels"])

    def test_fout_geeft_de_melding_van_opslaan(self) -> None:
        recept = self.vormen["01_pct"]
        body = self._structuur(recept, "80")
        body["name"] = ""
        resp = self._post(recept, {"structuur": body})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_ongeldige_json(self) -> None:
        resp = self.client.post(
            url(self.vormen["01_pct"]), data="{", content_type="application/json"
        )
        self.assertEqual(resp.status_code, 400)
        resp = self._post(self.vormen["01_pct"], [1])
        self.assertEqual(resp.status_code, 400)

    def test_andere_bakkerij_en_niet_ingelogd(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd voorbeeld")
        self.assertEqual(self._post(vreemd, {}).status_code, 404)
        self.assertIn(
            self._post(self.vormen["01_pct"], {}, client=self.other_client).status_code, (403, 404)
        )
        self.client.logout()
        self.assertEqual(self._post(self.vormen["01_pct"], {}).status_code, 302)

    def test_alleen_post(self) -> None:
        self.assertEqual(self.client.get(url(self.vormen["01_pct"])).status_code, 405)

    def test_demo_laat_het_voorbeeld_door_maar_niet_opslaan(self) -> None:
        stad = "bakery_backoffice.urls"
        self.assertTrue(
            demo_schrijven_toegestaan(stad, "/recipes/api/recipes/7/rekenblad/voorbeeld/")
        )
        self.assertFalse(
            demo_schrijven_toegestaan(stad, "/recipes/api/recipes/7/structure-update/")
        )
