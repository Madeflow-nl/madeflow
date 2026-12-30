"""Proefset: de getypte wijziging (R9b1) = de oude invoer, voor elke vorm en elk K-geval.

Per vorm dezelfde stappen als de proefset typen (gram, %, batch, verlies, aantal): één keer met de
hele vorm (``typen.py``, de invoer van nu) en één keer als ``{veld, sleutel, waarde, eenheid}`` op
het regel-id. Het voorbeeld geeft dezelfde grammen, opslaan bewaart hetzelfde (``staat``) en het
rekenblad daarna is gelijk. Elke stap draait in een teruggedraaide transactie; weigert de oude weg,
dan weigert de nieuwe ook.

Verwacht anders (met reden, mag alleen krimpen):
- een deeg dat ook na 0044/0051 niet eenduidig is: de getypte wijziging weigert met de melding van
  G1 (eigenaar R7c); de oude invoer leidt de rekenwijze nog uit het formulier af of gaat de oude
  schrijfweg. Geen bestaand recept verandert;
- K6 gram: de oude invoer weigert het hele formulier ("Bloem-percentages moeten optellen tot
  100%", typen-g3 K6 op de lijst verwacht rood); de getypte wijziging raakt alleen de regel en gaat
  door (de regeltabel rekent, geen formuliercontrole);
- 34, 37 en IR11 gram/pct (een variant zonder vastgelegde rekenwijze, met regels of koppels die
  gram én percentage bewaren; eigenaar R7c): de oude structuuropslag kiest de rekenwijze uit wat
  het formulier stuurt (geen percentage meegestuurd = gram) en leest de regels dan op hun gram; de
  getypte wijziging leest ze zoals de productieopslag (``lees_vorm``: op hun percentage).
  Voorbeeld = opgeslagen geldt voor beide.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import transaction

from recipes.models import Recipe, RecipeComposition
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.services.recipe_calc import resolve_recipe_loss
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.test_proefset_werkvel import WerkvelHulp
from recipes.tests.harnas.typen import (
    eigen_regels,
    voorbeeld_en_opslaan,
    zet_aantal,
    zet_batch,
    zet_regel,
    zet_verlies,
)
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

D = Decimal


class _Terug(Exception):
    pass


def _grammen(blad: dict[str, Any]) -> dict[tuple[str, Any], float]:
    return {
        (sleutel, r["regel_id"] or r["ingredient_id"]): round(r["gram"] or 0, 2)
        for sleutel, rs in blad["regels"].items()
        for r in rs
    }


def _rond(stap: Callable[[], Any]) -> Any:
    """*stap* in een transactie die wordt teruggedraaid; een weigering geeft ``"geweigerd"``."""
    uit: Any = None
    try:
        with transaction.atomic():
            uit = stap()
            raise _Terug
    except _Terug:
        return uit
    except ValidationError:
        return "geweigerd"


def _scenarios(recept: Recipe) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """(naam, oude invoer, getypte wijziging) zoals de proefset typen ze kiest."""
    blad = rekenblad(recept)
    if not blad["heeft_gewicht"]:
        return []
    regels = eigen_regels(blad, recept)
    uit: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    gram = next((i for i, r in enumerate(regels) if not r["is_flour"] and r["gram"]), None)
    if gram is not None:
        doel = D(str(round(regels[gram]["gram"] * 1.1 + 7)))
        uit.append(
            (
                "gram",
                {"structuur_invoer": zet_regel(recept, gram, "gram", doel)},
                {
                    "veld": "regel",
                    "sleutel": str(regels[gram]["regel_id"]),
                    "eenheid": "g",
                    "waarde": doel,
                },
            )
        )
    pct = next((i for i, r in enumerate(regels) if not r["is_flour"] and r["percentage"]), None)
    if pct is not None:
        doel = (D(str(regels[pct]["percentage"])) + 1).quantize(D("0.0001"))
        uit.append(
            (
                "pct",
                {"structuur_invoer": zet_regel(recept, pct, "pct", doel)},
                {
                    "veld": "regel",
                    "sleutel": str(regels[pct]["regel_id"]),
                    "eenheid": "pct",
                    "waarde": doel,
                },
            )
        )
    if blad["batch"]:
        batch = (D(str(blad["batch"])) * D("1.1")).quantize(D("0.01"))
        uit.append(
            (
                "batch",
                {"productie_invoer": zet_batch(recept, batch)},
                {"veld": "batch", "sleutel": "", "eenheid": "g", "waarde": batch},
            )
        )
    verlies = resolve_recipe_loss(recept)[0] + 2
    uit.append(
        (
            "verlies",
            {"productie_invoer": zet_verlies(recept, verlies)},
            {"veld": "productieverlies", "sleutel": "", "eenheid": "pct", "waarde": verlies},
        )
    )
    aantal = (recept.default_quantity or 1) + 3
    uit.append(
        (
            "aantal",
            {"productie_invoer": zet_aantal(recept, aantal)},
            {"veld": "aantal", "sleutel": "", "eenheid": "", "waarde": D(aantal)},
        )
    )
    return uit


NIET_EENDUIDIG = {
    "11_voordeeg_gram_hoofd",
    "11_voordeeg_gram_los",
    "13_koppel_leeg_hoofd",
    "13_koppel_leeg_los",
    "15_twee_koppels_gemengd",
    "21_liberte_met_pct",
    "23_eigen_plus_pctkoppel",
    "24_eigen_plus_legekoppel",
    "54_batch_invoer_koppel",
}
VERWACHT_ANDERS = {
    "K6 gram",
    "34_variant_pct_en_gram gram",
    "34_variant_pct_en_gram pct",
    "37_variant_eigen_en_soaker_gram gram",
    "37_variant_eigen_en_soaker_gram pct",
    "IR11 Cruffin pistache gram",
    "IR11 Cruffin pistache pct",
}


class ProefsetGetyptTests(WerkvelHulp):
    def _oud(self, recept: Recipe, invoer: dict[str, Any]) -> Any:
        def stap() -> Any:
            vooraf, na = voorbeeld_en_opslaan(recept, self.tenant, **invoer)
            return _grammen(vooraf), staat(Recipe.objects.get(pk=recept.pk)), _grammen(na)

        return _rond(stap)

    def _nieuw(self, recept: Recipe, getypt: dict[str, Any]) -> Any:
        def stap() -> Any:
            vooraf = voorbeeld_getypt(recept, self.tenant, [getypt])
            vers = Recipe.objects.get(pk=recept.pk)
            sla_getypt_op(vers, self.tenant, [getypt], loaded_updated_at=vers.updated_at)
            na = rekenblad(Recipe.objects.get(pk=recept.pk))
            return _grammen(vooraf), staat(Recipe.objects.get(pk=recept.pk)), _grammen(na)

        return _rond(stap)

    def _vergelijk(self, vormen: dict[str, Recipe]) -> list[str]:
        # Zoals in productie: rekenwijze en batch gevuld door 0044/0051 (R3); wat dan nog niet
        # eenduidig is, is R7c.
        importlib.import_module("recipes.migrations.0051_batch_g_vullen").vul(apps, None)
        kinderen = set(RecipeComposition.objects.values_list("child_recipe_id", flat=True))
        anders: list[str] = []
        getoetst = 0
        for naam, recept in sorted(vormen.items()):
            if recept.pk in kinderen:
                continue
            self._producten(naam, recept)
            for stap, oud_invoer, getypt in _scenarios(Recipe.objects.get(pk=recept.pk)):
                oud = self._oud(Recipe.objects.get(pk=recept.pk), oud_invoer)
                nieuw = self._nieuw(Recipe.objects.get(pk=recept.pk), getypt)
                getoetst += 1
                if naam in NIET_EENDUIDIG:
                    self.assertEqual(nieuw, "geweigerd", naam)
                    continue
                if nieuw != "geweigerd" and nieuw[0] != nieuw[2]:
                    anders.append(f"{naam} {stap} voorbeeld")
                if oud != nieuw:
                    anders.append(f"{naam} {stap}")
        self.assertGreater(getoetst, 20)
        return anders

    def test_vormen(self) -> None:
        vormen = bouw_vormen(self.tenant)
        self.assertLessEqual(NIET_EENDUIDIG, set(vormen))
        self.assertEqual(
            set(self._vergelijk(vormen)), {v for v in VERWACHT_ANDERS if v[0] in "0123456789"}
        )

    def test_internetrecepten(self) -> None:
        self.assertEqual(
            set(self._vergelijk(bouw_internet(self.tenant))),
            {v for v in VERWACHT_ANDERS if v.startswith("IR")},
        )

    def test_k_vormen(self) -> None:
        self.assertEqual(set(self._vergelijk(bouw_k_vormen(self.tenant))), {"K6 gram"})

    def test_k19_tweede_waterregel_via_het_regel_id(self) -> None:
        """K19: dubbel ingrediënt, een nieuwe regel en een hernoemd ingrediënt; de wijziging landt
        op de regel met dat id."""
        from recipes.models import Ingredient

        importlib.import_module("recipes.migrations.0051_batch_g_vullen").vul(apps, None)
        recept = Recipe.objects.get(pk=bouw_k_vormen(self.tenant)["K18"].pk)
        voor = {r["regel_id"]: r for r in eigen_regels(rekenblad(recept), recept)}
        water = [i for i, r in voor.items() if r["naam"] == "Water"]
        self.assertEqual(len(water), 2)
        # Hernoemd: de sleutel is het regel-id, niet de naam.
        Ingredient.objects.filter(tenant=self.tenant, name="Water").update(name="Kraanwater")
        zout = Ingredient.objects.create(tenant=self.tenant, name="Zeezout")
        getypt = [
            {
                "veld": "regel",
                "sleutel": str(water[1]),
                "eenheid": "g",
                "waarde": D("200"),
                "ingredient": None,
            },
            {
                "veld": "nieuwe_regel",
                "sleutel": "nieuw-1",
                "eenheid": "g",
                "waarde": D("9"),
                "ingredient": zout.pk,
            },
            {
                "veld": "regel",
                "sleutel": "nieuw-1",
                "eenheid": "g",
                "waarde": D("12"),
                "ingredient": None,
            },
        ]
        vooraf = voorbeeld_getypt(recept, self.tenant, getypt)
        sla_getypt_op(recept, self.tenant, getypt, loaded_updated_at=recept.updated_at)
        na = eigen_regels(rekenblad(Recipe.objects.get(pk=recept.pk)), recept)
        per_id = {r["regel_id"]: r for r in na}
        self.assertAlmostEqual(per_id[water[1]]["gram"], 200, delta=0.01)
        self.assertAlmostEqual(per_id[water[0]]["gram"], voor[water[0]]["gram"], delta=0.01)
        nieuw = [r for r in na if r["naam"] == "Zeezout"]
        self.assertEqual(len(nieuw), 1)
        self.assertAlmostEqual(nieuw[0]["gram"], 12, delta=0.01)

        # Voorbeeld = opgeslagen.
        def namen(regels: list[dict[str, Any]]) -> list[tuple[str, float]]:
            return sorted((r["naam"], round(r["gram"] or 0, 2)) for r in regels)

        self.assertEqual(namen(eigen_regels(vooraf, recept)), namen(na))
