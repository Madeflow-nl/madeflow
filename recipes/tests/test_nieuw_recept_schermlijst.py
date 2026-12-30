"""De echte lijst van het scherm bij een nieuw (of leeg) recept, in klikvolgorde (wortel W1).

De lijsten zijn opgenomen uit het scherm (``tests-browser/unit/recipe-nieuw-schermlijst.spec.js``,
fixture ``tests-browser/fixtures/schermlijst-nieuw-recept.json``), niet netjes geordend: zo ziet de
server wat de bakker klikte (bakkersproef hertest C en koude blik 4d75c0e1a, 10 dec 2026).

Regel "leeg vel" (besluit productowner 10 dec, "1a"): zolang het recept leeg is, leest de server de
lijst als eindstand. Een batch vóór de eerste regel zet die regel; een regel ná de batch blijft het
getypte gewicht en de batch groeit mee, net als bij een bestaand recept (koude blik f87a5ff34 M1,
akkoord productowner 10 dec op 1a).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.urls import reverse

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt

D = Decimal
FIXTURE = Path(settings.BASE_DIR) / "tests-browser" / "fixtures" / "schermlijst-nieuw-recept.json"


def _fixture() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data


class SchermlijstBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fixture = _fixture()
        self.ids: dict[int, int] = {}
        for oud, ing in self.fixture["ingredienten"].items():
            nieuw = Ingredient.objects.create(
                tenant=self.tenant, name=f"SL-{ing['naam']}", category=ing["categorie"]
            )
            self.ids[int(oud)] = nieuw.pk

    def _post(self, naam: str, body: dict[str, Any]) -> Any:
        return self.client.post(
            reverse(f"recipes:{naam}"), json.dumps(body), content_type="application/json"
        )

    def _leeg(self, naam: str) -> Recipe:
        """Een leeg recept zoals "+ Subrecept -> nieuw" het aanmaakt."""
        r = self._post("api_recipe_create", {"name": naam, "leeg_subrecept": True})
        self.assertEqual(r.status_code, 201, r.content)
        return Recipe.objects.get(pk=r.json()["id"])

    def _lijst(self, naam: str, kind: Recipe | None = None) -> list[dict[str, Any]]:
        """De opgenomen lijst *naam* met de ingrediënten en het subrecept van deze test."""
        uit = []
        for w in self.fixture["lijsten"][naam]["wijzigingen"]:
            w = dict(w)
            if w.get("ingredient"):
                w["ingredient"] = self.ids[w["ingredient"]]
            if w.get("kind"):
                assert kind is not None
                w["kind"] = kind.pk
            uit.append(w)
        return uit

    def _grammen(self, recept: Recipe) -> dict[str, D]:
        from recipes.services.rekenblad import rekenblad

        blad = rekenblad(recept)
        return {
            r["naam"].removeprefix("SL-"): D(str(r["gram"])).quantize(D("0.01"))
            for r in blad["regels"][f"0/{recept.pk}"]
        }

    def _koppel(self, recept: Recipe, kind: Recipe) -> float:
        """Het gewicht van het koppel naar *kind* zoals het rekenblad het toont."""
        from recipes.services.rekenblad import rekenblad

        return float(rekenblad(recept)["koppels"][str(kind.pk)])

    def _maak(self, naam: str, kind: Recipe | None = None) -> Any:
        return self._post(
            "api_recipe_create", {"wijzigingen": self._lijst(naam, kind), "kop": {"naam": naam}}
        )

    def _voorbeeld(self, naam: str, kind: Recipe | None = None) -> Any:
        return self._post(
            "api_recipe_rekenblad_voorbeeld_nieuw", {"wijzigingen": self._lijst(naam, kind)}
        )


class NieuwReceptSchermlijstTests(SchermlijstBasis):
    def test_rood1_regel_in_een_nieuw_subrecept(self) -> None:
        """Rood 1: regels, + Subrecept -> nieuw, speltbloem erin, daarna 120 g op het koppel."""
        desem = self._leeg("SL-Speltdesem")
        voorbeeld = self._voorbeeld("rood1", desem)
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["batch"], 1790.0)
        r = self._maak("rood1", desem)
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(
            self._grammen(recept), {"Bloem": D("1000"), "Water": D("650"), "Zout": D("20")}
        )
        self.assertAlmostEqual(self._koppel(recept, desem), 120.0, places=2)
        self.assertEqual(recept.batch_g, D("1790"))
        self.assertEqual(self._grammen(desem), {"Speltbloem": D("201")})
        # Elke regel in de audit met de bakker (koude blik 4d75c0e1a, L2).
        logs = ActivityLog.objects.filter(target_id__in=[recept.pk, desem.pk], target_type="recipe")
        self.assertTrue(logs.exists())
        self.assertFalse(logs.filter(actor__isnull=True).exists())

    def test_m1_batch_na_de_regels_van_een_nieuw_subrecept_blijft_2_kg(self) -> None:
        """M1: per batch, batch 2 kg, 4 stuks na de regels van een nieuw subrecept: 2 kg."""
        desem = self._leeg("SL-Speltdesem")
        voorbeeld = self._voorbeeld("m1", desem)
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["batch"], 2000.0)
        r = self._maak("m1", desem)
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(recept.batch_g, D("2000"))
        self.assertEqual(r.json()["batch_g"], "2000.00")
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.default_quantity, 4)
        self.assertEqual(self._grammen(desem), {"Bloem": D("200"), "Water": D("200")})

    def test_rood4_batch_voor_de_eerste_regel(self) -> None:
        """Rood 4 op een nieuw recept: per batch, batch 2,2 kg, dan pas de eerste regel."""
        voorbeeld = self._voorbeeld("rood4")
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["batch"], 2200.0)
        r = self._maak("rood4")
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual((recept.batch_g, recept.batch_invoer), (D("2200"), True))
        self.assertEqual(self._grammen(recept), {"Speltbloem": D("2200")})

    def test_regel_na_de_batch_blijft_het_getypte_gewicht(self) -> None:
        """Koude blik f87a5ff34 M1 (1a): bloem 1000, per batch, batch 2 kg, dan water 650 g.

        Water blijft 650 g en de batch groeit naar 2650, zoals bij een bestaand recept."""
        voorbeeld = self._voorbeeld("regel_na_batch")
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["batch"], 2650.0)
        r = self._maak("regel_na_batch")
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(self._grammen(recept), {"Bloem": D("2000"), "Water": D("650")})
        self.assertEqual((recept.batch_g, recept.batch_invoer), (D("2650"), True))

    def test_rood4_en_daarna_een_regel(self) -> None:
        """Batch 2,2 kg vóór de eerste regel zet die regel; water erna blijft 650 g (1a)."""
        voorbeeld = self._voorbeeld("rood4_daarna")
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["batch"], 2850.0)
        r = self._maak("rood4_daarna")
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(self._grammen(recept), {"Speltbloem": D("2200"), "Water": D("650")})
        self.assertEqual(recept.batch_g, D("2850"))

    def test_gewicht_op_een_leeg_subrecept_weegt_0_g(self) -> None:
        """360 g op een leeg subrecept: het koppel volgt de regels (2a), server en scherm 0 g."""
        desem = self._leeg("SL-Speltdesem")
        voorbeeld = self._voorbeeld("leeg_subrecept", desem)
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["batch"], 1670.0)
        koppels = voorbeeld.json()["koppel_regels"]
        self.assertEqual([k["gram"] for k in koppels.values()], [0.0])
        r = self._maak("leeg_subrecept", desem)
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(recept.batch_g, D("1670"))
        self.assertEqual(self._koppel(recept, desem), 0.0)
        self.assertTrue(
            RecipeComposition.objects.filter(parent_recipe=recept, child_recipe=desem).exists()
        )

    def test_aanmaken_wijzigt_geen_gedeeld_subrecept(self) -> None:
        """Koude blik f87a5ff34 L1: een eigen API-aanroep met een bestaand subrecept dat al in een
        ander recept zit, plus een regel erin, weigert (zoals live: een gedeeld subrecept wijzig
        je alleen in een proef). Spijs en Kerststol blijven zoals ze waren."""
        spijs = self._leeg("SL-Spijs")
        kerststol = self._leeg("SL-Kerststol")
        bloem = self.ids[11]
        spijs = sla_getypt_op(
            spijs,
            self.tenant,
            [
                {
                    "veld": "nieuwe_regel",
                    "sleutel": "n1",
                    "waarde": 500,
                    "eenheid": "g",
                    "ingredient": bloem,
                }
            ],
            loaded_updated_at=spijs.updated_at,
        )
        RecipeComposition.objects.create(
            parent_recipe=kerststol, child_recipe=spijs, amount_grams=D("200")
        )
        voor = self._grammen(spijs)
        lijst = [
            {
                "veld": "nieuwe_regel",
                "sleutel": "nieuw-1",
                "waarde": 1000,
                "eenheid": "g",
                "ingredient": bloem,
            },
            {
                "veld": "nieuw_koppel",
                "sleutel": "nieuw-2",
                "waarde": 300,
                "eenheid": "g",
                "kind": spijs.pk,
            },
            {
                "veld": "nieuwe_kindregel",
                "sleutel": "nieuw-3",
                "waarde": 10,
                "eenheid": "g",
                "kind": spijs.pk,
                "ingredient": self.ids[13],
            },
        ]
        for pad in ("api_recipe_rekenblad_voorbeeld_nieuw", "api_recipe_create"):
            with self.subTest(pad):
                r = self._post(pad, {"wijzigingen": lijst, "kop": {"naam": "SL-Gedeeld"}})
                self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(Recipe.objects.filter(name="SL-Gedeeld").exists())
        self.assertEqual(self._grammen(spijs), voor)
        # Zonder regel erin mag het wel: het subrecept zelf verandert dan niet.
        r = self._post(
            "api_recipe_create", {"wijzigingen": lijst[:2], "kop": {"naam": "SL-Gedeeld"}}
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self._grammen(spijs), voor)

    def test_verlies_van_100_procent_weigert(self) -> None:
        """Verlies >= 100 % weigert, ook bij aanmaken (koude blik 69e148947, M2)."""
        self.assertEqual(self._voorbeeld("verlies100").status_code, 400)
        r = self._maak("verlies100")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(Recipe.objects.filter(name="verlies100").exists())


class LeegReceptSchermlijstTests(SchermlijstBasis):
    """Dezelfde lijsten op een opgeslagen, leeg recept (live en in een proef): dezelfde uitkomst."""

    def test_rood4_op_een_leeg_recept_in_een_proef_en_live(self) -> None:
        recept = self._leeg("SL-Leeg desem")
        blad = voorbeeld_getypt(recept, self.tenant, self._lijst("rood4"), in_proef=True)
        self.assertEqual(blad["batch"], 2200.0)
        recept = sla_getypt_op(
            recept, self.tenant, self._lijst("rood4"), loaded_updated_at=recept.updated_at
        )
        self.assertEqual((recept.batch_g, recept.batch_invoer), (D("2200"), True))

    def test_m1_op_een_leeg_recept_live(self) -> None:
        recept = self._leeg("SL-Leeg brood")
        desem = self._leeg("SL-Speltdesem")
        recept = sla_getypt_op(
            recept, self.tenant, self._lijst("m1", desem), loaded_updated_at=recept.updated_at
        )
        self.assertEqual((recept.batch_g, recept.default_quantity), (D("2000"), 4))

    def test_regel_na_batch_op_een_leeg_recept_live_en_in_een_proef(self) -> None:
        recept = self._leeg("SL-Leeg brood")
        blad = voorbeeld_getypt(recept, self.tenant, self._lijst("regel_na_batch"), in_proef=True)
        self.assertEqual(blad["batch"], 2650.0)
        recept = sla_getypt_op(
            recept, self.tenant, self._lijst("regel_na_batch"), loaded_updated_at=recept.updated_at
        )
        self.assertEqual(self._grammen(recept), {"Bloem": D("2000"), "Water": D("650")})
