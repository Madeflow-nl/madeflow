"""Omzetting per vorm (COMMIT_R7c): elk deeg krijgt een rekenwijze, het scherm blijft.

Per recept (``maak_eenduidig``). Alleen verzonnen data: de harnasvormen (vormen, K-vormen,
internetrecepten). De hele bakkerij en een genest voordeeg: ``test_services_omzetting_bakkerij``.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.batch_vullen import motor_koppelgewichten
from recipes.services.calc.bereken import Batch, bereken, standaardbatch_g
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze
from recipes.services.omzetting_per_vorm import (
    GRENS,
    VORM_7,
    herken_vorm,
    maak_eenduidig,
    pas_toe_op,
    plan_voor,
    scherm_per_regel,
)
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen, koppel, regels

D = Decimal

V = {
    "1": ("13_koppel_leeg_hoofd", "13_koppel_leeg_los"),
    "2": ("11_voordeeg_gram_hoofd", "11_voordeeg_gram_los", "54_batch_invoer_koppel"),
    "3": ("21_liberte_met_pct", "23_eigen_plus_pctkoppel"),
    "4": ("24_eigen_plus_legekoppel",),
    "5": ("33_variant_gram", "35_variant_soaker_gram", "37_variant_eigen_en_soaker_gram"),
}
K = {"2": ("K16",), "5": ("K1", "K5", "K6", "K14"), "6": ("K2",)}


def gevallen(
    v: dict[str, Recipe], k: dict[str, Recipe], ir: dict[str, Recipe]
) -> dict[str, tuple[str, Recipe]]:
    """Per proefvorm de verwachte vorm en het recept."""
    uit = {n: (vorm, v[n]) for vorm, namen in V.items() for n in namen}
    uit |= {n: (vorm, k[n]) for vorm, namen in K.items() for n in namen}
    uit["IR11 Cruffin"] = ("5", ir["IR11 Cruffin pistache"])
    return uit


def schaalt_mee(test: MadeFlowTestCase, recept: Recipe) -> None:
    """Bij 2x de batch weegt elke tak 2x zoveel."""
    batch = standaardbatch_g(recept)
    assert batch is not None
    een = motor_koppelgewichten(bereken(recept, Batch(batch)), recept.pk)
    twee = motor_koppelgewichten(bereken(recept, Batch(batch * 2)), recept.pk)
    for kind, gram in een.items():
        test.assertLessEqual(abs(twee[kind] - 2 * gram), D("0.05"), kind)


class OmzettingPerVormTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.v = bouw_vormen(self.tenant)
        self.k = bouw_k_vormen(self.tenant)
        self.gevallen = gevallen(self.v, self.k, bouw_internet(self.tenant))

    def test_herkent_de_vorm(self) -> None:
        for naam, (vorm, recept) in self.gevallen.items():
            with self.subTest(recept=naam):
                self.assertEqual(herken_vorm(recept)[0], vorm)
        self.assertEqual(herken_vorm(self.v["34_variant_pct_en_gram"])[0], "7")
        self.assertEqual(herken_vorm(self.k["K11"]), ("", "eenduidig"))  # vorm 6 zonder gram

    def test_scherm_gelijk_eenduidig_en_twee_keer_schaalt_mee(self) -> None:
        for naam, (vorm, recept) in self.gevallen.items():
            with self.subTest(recept=naam):
                voor = scherm_per_regel(recept)
                maak_eenduidig(recept)
                recept.refresh_from_db()
                self.assertTrue(afgeleide_rekenwijze(recept).eenduidig)
                self.assertEqual(recept.rekenwijze, "gram" if vorm in "34" else "pct")
                na = scherm_per_regel(recept)
                self.assertEqual(set(na), set(voor))
                for sleutel, gram in voor.items():
                    self.assertLessEqual(abs(na[sleutel] - gram), GRENS, sleutel)
                self.assertEqual(
                    recept.batch_g,
                    sum((g for s, g in voor.items() if not s.startswith("tak>")), D(0)).quantize(
                        D("0.0001")
                    ),
                )
                schaalt_mee(self, recept)

    def test_vorm_1b_krijgt_nul_procent(self) -> None:
        leeg = Recipe.objects.create(tenant=self.tenant, name="Proef 1b alleen procent")
        regels(leeg, self.tenant, [("Tarwebloem", "100", None), ("Water", "100", None)])
        brood = Recipe.objects.create(
            tenant=self.tenant, name="Proef 1b brood", final_weight=D("800")
        )
        regels(brood, self.tenant, [("Tarwebloem", "100", "1000"), ("Water", "60", "600")])
        koppel(brood, leeg)
        voor = scherm_per_regel(brood)
        self.assertEqual(herken_vorm(brood)[0], "1b")
        maak_eenduidig(brood)
        brood.refresh_from_db()
        self.assertEqual(brood.rekenwijze, "pct")
        self.assertEqual(RecipeComposition.objects.get(parent_recipe=brood).percentage, 0)
        na = scherm_per_regel(brood)  # 0 g blijft 0 g: de tak staat er nu met nullen
        self.assertEqual({k: v for k, v in na.items() if v}, {k: v for k, v in voor.items() if v})

    def test_vorm_7_weigert_en_blijft_ongemoeid(self) -> None:
        recept = self.v["34_variant_pct_en_gram"]
        rijen = list(RecipeIngredient.objects.filter(recipe=recept).values_list("percentage"))
        with self.assertRaisesMessage(ValidationError, VORM_7):
            maak_eenduidig(recept)
        self.assertEqual(
            list(RecipeIngredient.objects.filter(recipe=recept).values_list("percentage")), rijen
        )

    def test_plan_voor_en_pas_toe_op(self) -> None:
        recept = self.v["13_koppel_leeg_hoofd"]
        plan = plan_voor(recept)
        self.assertEqual(plan.vorm, "1")
        uit = pas_toe_op(recept, plan, None)
        self.assertEqual((uit.omgezet, uit.eenduidig), (True, True))
        self.assertEqual(uit.batch_na, Recipe.objects.get(pk=recept.pk).batch_g)
