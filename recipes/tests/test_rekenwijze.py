"""De rekenwijze van een deeg: de zuivere regel en het vastleggen na een schrijfactie (ADR-0027)."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import (
    Koppel,
    Regel,
    afgeleide_rekenwijze,
    bepaal,
    leg_rekenwijze_vast,
)
from recipes.tests.harnas.vormen import bouw_vormen

D = Decimal


def regel(pct: str | None, gram: str | None, meel: bool = False) -> Regel:
    return Regel(D(pct) if pct else None, D(gram) if gram else None, meel)


def koppel(
    pct: str | None, gram: str | None, rol: str = "voorbereiding", meel: bool = True
) -> Koppel:
    return Koppel(rol, D(pct) if pct else None, D(gram) if gram else None, meel)


DEEG = [regel("100", None, True), regel("65", None), regel("2", None)]
DEEG_BEIDE = [regel("100", "500", True), regel("65", "325"), regel("2", "10")]
GRAM = [regel(None, "585"), regel(None, "1000")]


class BepaalTests(SimpleTestCase):
    def test_procentdeeg(self) -> None:
        uit = bepaal(DEEG, [koppel("20", None)])
        self.assertEqual((uit.recept, uit.koppels, uit.eenduidig), ("pct", ("pct",), True))

    def test_procent_en_grammen_op_dezelfde_regel_is_procent(self) -> None:
        """Zo rekent de motor het nu: een gevuld percentage wint."""
        self.assertEqual(bepaal(DEEG_BEIDE, []).recept, "pct")

    def test_gramdeeg_zonder_meel(self) -> None:
        uit = bepaal(GRAM, [koppel(None, "196", meel=False)])
        self.assertEqual((uit.recept, uit.koppels), ("gram", ("gram",)))

    def test_alleen_koppels_in_grammen(self) -> None:
        uit = bepaal([], [koppel(None, "196"), koppel(None, "201")])
        self.assertEqual((uit.recept, uit.koppels), ("gram", ("gram", "gram")))

    def test_variant_op_basisdeeg(self) -> None:
        uit = bepaal(
            [regel("25", None)], [koppel(None, None, "basisdeeg"), koppel("15", None, meel=False)]
        )
        self.assertEqual((uit.recept, uit.koppels), ("pct", ("rest", "pct")))

    def test_kale_variant(self) -> None:
        uit = bepaal([], [koppel(None, None, "basisdeeg")])
        self.assertEqual((uit.recept, uit.koppels), ("pct", ("rest",)))

    def test_basisdeeg_zonder_meel_is_eenduidig(self) -> None:
        """Vorm 6 (R7c): de extra's zijn een percentage van het hele basisdeeg."""
        uit = bepaal([], [koppel(None, None, "basisdeeg", meel=False)])
        self.assertEqual((uit.recept, uit.koppels), ("pct", ("rest",)))

    def test_niet_eenduidig(self) -> None:
        gevallen = {
            "koppel in grammen in een procentdeeg": (DEEG, [koppel(None, "180")]),
            "koppel zonder hoeveelheid": (DEEG, [koppel(None, None)]),
            "regel met alleen grammen in een procentdeeg": (DEEG + [regel(None, "40")], []),
            "percentage zonder eigen meel": ([regel("4", "30")], [koppel(None, "800")]),
            "eigen gramregel naast een basisdeeg": (
                [regel(None, "125")],
                [koppel(None, None, "basisdeeg")],
            ),
            "vulling op vast gewicht in een variant": (
                [regel("49", "250")],
                [koppel(None, None, "basisdeeg"), koppel(None, "300", meel=False)],
            ),
            "gramkoppel zonder hoeveelheid": (GRAM, [koppel(None, None, meel=False)]),
            "leeg recept": ([], []),
        }
        for naam, (regels, koppels) in gevallen.items():
            with self.subTest(geval=naam):
                uit = bepaal(regels, koppels)
                self.assertFalse(uit.eenduidig)
                self.assertEqual(uit.recept, "")
                self.assertEqual(set(uit.koppels) - {""}, set())
                self.assertTrue(uit.reden)


class VastleggenTests(MadeFlowTestCase):
    def test_harnasvormen_krijgen_de_verwachte_rekenwijze(self) -> None:
        vormen = bouw_vormen(self.tenant)
        verwacht = {
            "01_pct": "pct",
            "02_gram_met_pct": "pct",
            "03_gram_zonder_pct": "gram",
            "04_zonder_bloem": "gram",
            "10_voordeeg_pct_hoofd": "pct",
            "11_voordeeg_gram_hoofd": "",
            "13_koppel_leeg_los": "",
            "16_genest": "pct",
            "20_liberte": "gram",
            "21_liberte_met_pct": "",
            "22_zakje": "gram",
            "30_variant_kaal": "pct",
            "31_variant_pct": "pct",
            "33_variant_gram": "",
            "35_variant_soaker_gram": "",
            "36_variant_soaker_pct": "pct",
        }
        for naam, wijze in verwacht.items():
            with self.subTest(vorm=naam):
                self.assertEqual(leg_rekenwijze_vast(vormen[naam]).recept, wijze)
                vormen[naam].refresh_from_db()
                self.assertEqual(vormen[naam].rekenwijze, wijze)

    def test_koppels_krijgen_hun_rekenwijze_en_updated_at_blijft(self) -> None:
        vormen = bouw_vormen(self.tenant)
        variant = vormen["36_variant_soaker_pct"]
        voor = Recipe.objects.get(pk=variant.pk).updated_at
        leg_rekenwijze_vast(variant)
        wijzen = dict(
            RecipeComposition.objects.filter(parent_recipe=variant).values_list(
                "role", "rekenwijze"
            )
        )
        self.assertEqual(wijzen, {"basisdeeg": "rest", "voorbereiding": "pct"})
        self.assertEqual(Recipe.objects.get(pk=variant.pk).updated_at, voor)

    def test_vastleggen_is_herhaalbaar_zonder_iets_te_veranderen(self) -> None:
        recept = bouw_vormen(self.tenant)["10_voordeeg_pct_hoofd"]
        leg_rekenwijze_vast(recept)
        self.assertTrue(afgeleide_rekenwijze(recept).eenduidig)
        voor = Recipe.objects.get(pk=recept.pk).updated_at
        with self.assertNumQueries(4):  # regels, koppels, meel van het kind, één UPDATE op 0 rijen
            leg_rekenwijze_vast(recept)
        self.assertEqual(Recipe.objects.get(pk=recept.pk).updated_at, voor)

    def test_databaseregel_weigert_een_rekenwijze_die_niet_bij_de_velden_past(self) -> None:
        recept = bouw_vormen(self.tenant)["10_voordeeg_pct_hoofd"]
        koppeling = RecipeComposition.objects.get(parent_recipe=recept)
        for wijze in ("gram", "rest"):
            with self.subTest(wijze=wijze), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    RecipeComposition.objects.filter(pk=koppeling.pk).update(rekenwijze=wijze)
