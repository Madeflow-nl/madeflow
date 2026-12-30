"""Het rekenblad-endpoint: wat het scherm toont komt van de server (ADR-0027)."""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_vormen


def url(recept: Recipe) -> str:
    return f"/recipes/api/recipes/{recept.pk}/rekenblad/"


class RekenbladViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def test_rekenblad_van_een_procentrecept(self) -> None:
        recept = self.vormen["10_voordeeg_pct_hoofd"]
        resp = self.client.get(url(recept))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["recept_id"], recept.pk)
        self.assertNotIn("heeft_stuksgewicht", data)  # R16f: de rekenkern leest het stuk niet
        eigen = data["regels"][f"0/{recept.pk}"]
        self.assertEqual([r["naam"] for r in eigen], ["Tarwebloem", "Water", "Zout"])
        self.assertTrue(all(r["regel_id"] for r in eigen))
        self.assertEqual(len(data["regels"]), 2)  # het recept en zijn voordeeg
        self.assertAlmostEqual(data["batch"], sum(productie(recept).values()), delta=0.05)

    def test_dubbel_ingredient_blijft_twee_regels(self) -> None:
        recept = self.vormen["05_dubbel_pct"]
        eigen = self.client.get(url(recept)).json()["regels"][f"0/{recept.pk}"]
        water = [r for r in eigen if r["naam"] == "Water"]
        self.assertEqual(len(water), 2)
        self.assertNotEqual(water[0]["regel_id"], water[1]["regel_id"])
        self.assertNotEqual(water[0]["gram"], water[1]["gram"])

    def test_recept_zonder_enig_gewicht_toont_geen_grammen(self) -> None:
        recept = self.vormen["55_zonder_stuksgewicht"]
        data = self.client.get(url(recept)).json()
        self.assertFalse(data["heeft_gewicht"])
        self.assertIsNone(data["batch"])

    def test_recept_van_een_andere_bakkerij_bestaat_niet(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd rekenblad")
        self.assertEqual(self.client.get(url(vreemd)).status_code, 404)
        self.assertIn(self.other_client.get(url(self.vormen["01_pct"])).status_code, (403, 404))

    def test_niet_ingelogd_wordt_doorgestuurd(self) -> None:
        self.client.logout()
        resp = self.client.get(url(self.vormen["01_pct"]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_alleen_lezen(self) -> None:
        self.assertEqual(self.client.post(url(self.vormen["01_pct"])).status_code, 405)

    def test_querybudget(self) -> None:
        """Vast aantal vragen per deeg in de boom, geen vraag per regel."""
        enkel = self.vormen["01_pct"]
        met_voordeeg = self.vormen["10_voordeeg_pct_hoofd"]
        self.client.get(url(enkel))  # warm (sessie, bakkerij)
        with self.assertNumQueries(self._aantal(enkel)):
            self.client.get(url(enkel))
        self.assertLessEqual(self._aantal(met_voordeeg) - self._aantal(enkel), 4)

    def _aantal(self, recept: Recipe) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            self.client.get(url(recept))
        return len(ctx.captured_queries)

    def test_detail_antwoord_meldt_de_sleutels(self) -> None:
        recept = self.vormen["10_voordeeg_pct_hoofd"]
        detail = self.client.get(f"/recipes/api/recipes/{recept.pk}/").json()
        # Geen schakelaar meer (COMMIT_15): elke bakkerij rekent via de server.
        self.assertNotIn("rekenblad_aan", detail)
        self.assertNotIn("maak_producten", detail)
        self.assertTrue(all(i["regel_id"] for i in detail["ingredients"]))
        self.assertTrue(all(c["koppel_id"] for c in detail["components"]))
        self.assertTrue(all(i["regel_id"] for c in detail["components"] for i in c["ingredients"]))

    def test_geneste_regels_dragen_hun_sleutel(self) -> None:
        recept = self.vormen["16_genest"]
        detail = self.client.get(f"/recipes/api/recipes/{recept.pk}/").json()
        genest = detail["nested_compositions"]
        self.assertTrue(genest)
        self.assertTrue(all(i["regel_id"] for n in genest for i in n["ingredients"]))
