"""Een nieuw recept uit de lijst getypte wijzigingen, regel "leeg vel" (plan oude invoer weg, O4).

Besluit productowner 10 dec 2026 ("1a"): tot de eerste opslag houdt een getypt percentage op een regel die
geen meel is het meel vast en groeit de batch; op een bestaand recept blijft G4 (de batch blijft).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe
from recipes.services.recept_getypt import voorbeeld_getypt
from recipes.tests.harnas.vormen import regels

D = Decimal


def _nieuw(sleutel: str, ingredient: int, waarde: Any, eenheid: str) -> dict[str, Any]:
    return {
        "veld": "nieuwe_regel",
        "sleutel": sleutel,
        "waarde": waarde,
        "eenheid": eenheid,
        "ingredient": ingredient,
    }


class LeegVelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="LV-bloem", category="bloem"
        )
        self.water = Ingredient.objects.create(tenant=self.tenant, name="LV-water")

    def _post(self, naam: str, body: dict[str, Any]) -> Any:
        return self.client.post(
            reverse(f"recipes:{naam}"), json.dumps(body), content_type="application/json"
        )

    def _grammen(self, recept: Recipe) -> dict[str, Decimal]:
        from recipes.services.rekenblad import rekenblad

        blad = rekenblad(recept)
        return {r["naam"]: D(str(r["gram"])) for r in blad["regels"][f"0/{recept.pk}"]}

    def test_bloem_in_gram_en_water_in_procent_houdt_het_meel(self) -> None:
        lijst = [
            _nieuw("nieuw-1", self.bloem.pk, 1000, "g"),
            _nieuw("nieuw-2", self.water.pk, 65, "pct"),
        ]
        voorbeeld = self._post("api_recipe_rekenblad_voorbeeld_nieuw", {"wijzigingen": lijst})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        gram = {r["naam"]: r["gram"] for rs in voorbeeld.json()["regels"].values() for r in rs}
        self.assertEqual((gram["LV-bloem"], gram["LV-water"]), (1000.0, 650.0))
        self.assertEqual(voorbeeld.json()["batch"], 1650.0)
        r = self._post("api_recipe_create", {"wijzigingen": lijst, "kop": {"naam": "LV-brood"}})
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(self._grammen(recept), {"LV-bloem": D("1000"), "LV-water": D("650")})
        self.assertFalse(Recipe.objects.filter(name="Nieuw recept (voorbeeld)").exists())

    def test_bloem_in_procent_en_water_in_gram_weigert_niet(self) -> None:
        lijst = [
            _nieuw("nieuw-1", self.bloem.pk, 100, "pct"),
            _nieuw("nieuw-2", self.water.pk, 650, "g"),
        ]
        voorbeeld = self._post("api_recipe_rekenblad_voorbeeld_nieuw", {"wijzigingen": lijst})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        r = self._post(
            "api_recipe_create", {"wijzigingen": lijst, "kop": {"naam": "LV-water eerst"}}
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self._grammen(Recipe.objects.get(pk=r.json()["id"]))["LV-water"], D("650"))

    def test_op_een_bestaand_recept_blijft_g4(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="LV-bestaand", rekenwijze="pct", batch_g=D("1000")
        )
        regels(recept, self.tenant, [("LV-bloem", "100", None)])
        blad = voorbeeld_getypt(recept, self.tenant, [_nieuw("nieuw-1", self.water.pk, 65, "pct")])
        gram = {r["naam"]: r["gram"] for r in blad["regels"][f"0/{recept.pk}"]}
        self.assertEqual(blad["batch"], 1000.0)
        self.assertAlmostEqual(gram["LV-bloem"], 606.06, places=2)

    def test_productie_kop_en_batch(self) -> None:
        lijst = [
            _nieuw("nieuw-1", self.bloem.pk, 1000, "g"),
            _nieuw("nieuw-2", self.water.pk, 70, "pct"),
            {"veld": "per_batch", "sleutel": "", "waarde": 1, "eenheid": ""},
            {"veld": "aantal", "sleutel": "", "waarde": 17, "eenheid": ""},
            {"veld": "batch", "sleutel": "", "waarde": 3400, "eenheid": "g"},
            {"veld": "weekwater", "sleutel": "nieuw-2", "waarde": 1, "eenheid": ""},
        ]
        r = self._post(
            "api_recipe_create",
            {
                "wijzigingen": lijst,
                "kop": {"naam": "LV-batch", "bereiding": [{"instruction": "Kneden"}]},
            },
        )
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.default_quantity, 17)
        self.assertEqual(self._grammen(recept), {"LV-bloem": D("2000"), "LV-water": D("1400")})
        self.assertTrue(recept.recipe_ingredients.get(ingredient=self.water).is_weekwater)
        self.assertEqual(
            list(recept.preparation_steps.values_list("instruction", flat=True)), ["Kneden"]
        )

    def test_weigeringen(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="LV-vreemd")
        goed = [_nieuw("nieuw-1", self.bloem.pk, 1000, "g")]
        for body in (
            {"wijzigingen": goed},  # geen naam bij aanmaken
            {"wijzigingen": [_nieuw("nieuw-1", vreemd.pk, 10, "g")], "kop": {"naam": "LV-x"}},
            {
                "wijzigingen": [
                    {"veld": "regel", "sleutel": "nieuw-9", "waarde": 1, "eenheid": "g"}
                ],
                "kop": {"naam": "LV-y"},
            },
        ):
            with self.subTest(body=body):
                r = self._post("api_recipe_create", body)
                self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(Recipe.objects.filter(name__startswith="LV-").exists())


class SlepenTests(LeegVelTests):
    def test_slepen_telt_alleen_eigen_regels_zoals_het_scherm(self) -> None:
        """Koude blik 7f7b4953d, L2: na een eerder getypt subrecept kwam een gesleepte regel op een
        andere plek dan op het scherm (de server telde het subrecept mee)."""
        from recipes.models import RecipeIngredient

        poolish = Recipe.objects.create(tenant=self.tenant, name="LV-poolish", rekenwijze="pct")
        RecipeIngredient.objects.create(
            recipe=poolish, ingredient=self.bloem, percentage=D("100"), is_flour=True
        )
        poolish.batch_g = D("500")
        poolish.save()
        for plek, verwacht in ((0, ["LV-water", "LV-bloem"]), (1, ["LV-bloem", "LV-water"])):
            lijst = [
                {
                    "veld": "nieuw_koppel",
                    "sleutel": "nieuw-1",
                    "waarde": 200,
                    "eenheid": "g",
                    "kind": poolish.pk,
                },
                _nieuw("nieuw-2", self.bloem.pk, 500, "g"),
                _nieuw("nieuw-3", self.water.pk, 300, "g"),
                {"veld": "volgorde", "sleutel": "nieuw-3", "waarde": plek, "eenheid": ""},
            ]
            r = self._post(
                "api_recipe_create", {"wijzigingen": lijst, "kop": {"naam": f"LV-sleep{plek}"}}
            )
            self.assertEqual(r.status_code, 201, r.content)
            regels = Recipe.objects.get(pk=r.json()["id"]).recipe_ingredients.order_by(
                "display_order"
            )
            self.assertEqual([r.ingredient.name for r in regels], verwacht)


class LeegVelSubreceptTests(LeegVelTests):
    def test_getypte_grammen_met_een_subrecept_blijven_staan(self) -> None:
        """Bakkersproef 10 dec 2026 (1): bloem 500 g, water 300 g en een poolish van 200 g in een
        nieuw recept werden 400 / 240 / 160 g. Het koppel ging als percentage een procentdeeg in
        en dan bleef de batch (G4); leeg vel: een getypt gewicht blijft dat gewicht."""
        from recipes.models import RecipeIngredient

        poolish = Recipe.objects.create(tenant=self.tenant, name="LV-poolish")
        RecipeIngredient.objects.create(
            recipe=poolish, ingredient=self.bloem, percentage=D("100"), is_flour=True
        )
        RecipeIngredient.objects.create(recipe=poolish, ingredient=self.water, percentage=D("100"))
        lijst = [
            _nieuw("nieuw-1", self.bloem.pk, 500, "g"),
            _nieuw("nieuw-2", self.water.pk, 300, "g"),
            {
                "veld": "nieuw_koppel",
                "sleutel": "nieuw-3",
                "waarde": 200,
                "eenheid": "g",
                "kind": poolish.pk,
            },
        ]
        voorbeeld = self._post("api_recipe_rekenblad_voorbeeld_nieuw", {"wijzigingen": lijst})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        blad = voorbeeld.json()
        gram = {
            r["naam"]: r["gram"]
            for k, rs in blad["regels"].items()
            if k.startswith("0/")
            for r in rs
        }
        self.assertEqual((gram["LV-bloem"], gram["LV-water"]), (500.0, 300.0))
        self.assertEqual([k["gram"] for k in blad["koppel_regels"].values()], [200.0])
        r = self._post(
            "api_recipe_create", {"wijzigingen": lijst, "kop": {"naam": "LV-met-poolish"}}
        )
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(self._grammen(recept), {"LV-bloem": D("500"), "LV-water": D("300")})
        self.assertEqual(recept.batch_g, D("1000"))
