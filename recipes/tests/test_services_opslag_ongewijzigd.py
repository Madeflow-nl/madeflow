"""Opslaan zonder wijziging verandert niets, en een variant houdt zijn invoerstand (ADR-0027)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.schrijf import GewensteRegel, behoud_invoerstand
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import structuur_ongewijzigd
from recipes.tests.harnas.hulp import productie, staat
from recipes.tests.harnas.vormen import bouw_vormen

D = Decimal


def invoer(recept: Recipe) -> tuple[list[IngredientInput], list[ComponentInput]]:
    regels = [
        IngredientInput(
            ingredient_name=ri.ingredient.name,
            percentage=ri.percentage,
            amount_grams=ri.amount_grams,
            input_mode=ri.input_mode,
            is_flour=ri.is_flour,
            display_order=ri.display_order,
        )
        for ri in recept.recipe_ingredients.select_related("ingredient").order_by("display_order")
    ]
    koppels = [
        ComponentInput(
            child_recipe_id=c.child_recipe_id,
            role=c.role,
            is_main_dough_ingredient=c.is_main_dough_ingredient,
            display_order=c.display_order,
            amount_grams=c.amount_grams,
            percentage=c.percentage,
        )
        for c in RecipeComposition.objects.filter(parent_recipe=recept).order_by("display_order")
    ]
    return regels, koppels


class OpslagOngewijzigdTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def _opslaan(self, recept: Recipe, regels: Any, koppels: Any, **extra: Any) -> None:
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name=recept.name,
            ingredient_inputs=regels,
            component_inputs=koppels,
            input_mode=extra.pop("input_mode", recept.input_mode),
            loaded_updated_at=recept.updated_at,
            actor=self.user,
            **extra,
        )

    def test_ongewijzigd_herkent_de_opgeslagen_stand(self) -> None:
        for naam in ("01_pct", "11_voordeeg_gram_hoofd", "05_dubbel_pct", "36_variant_soaker_pct"):
            with self.subTest(vorm=naam):
                regels, koppels = invoer(self.vormen[naam])
                self.assertTrue(
                    structuur_ongewijzigd(self.vormen[naam], self.tenant, regels, koppels)
                )

    def test_elke_echte_wijziging_telt(self) -> None:
        recept = self.vormen["10_voordeeg_pct_hoofd"]
        regels, koppels = invoer(recept)
        gevallen: dict[str, tuple[Any, Any]] = {
            "ander percentage": (
                [*regels[:1], _met(regels[1], percentage=D("70")), *regels[2:]],
                koppels,
            ),
            "regel erbij": (
                [*regels, IngredientInput("Zaden", amount_grams=D("5"), display_order=9)],
                koppels,
            ),
            "regel eraf": (regels[:-1], koppels),
            "andere volgorde": (
                [_met(r, display_order=9 - i) for i, r in enumerate(regels)],
                koppels,
            ),
            "meelvlag om": ([_met(regels[0], is_flour=False), *regels[1:]], koppels),
            "koppel ander percentage": (regels, [_met(koppels[0], percentage=D("40"))]),
            "koppel eraf": (regels, []),
            "hoofddeegvlag om": (regels, [_met(koppels[0], is_main_dough_ingredient=False)]),
        }
        for naam, (r, k) in gevallen.items():
            with self.subTest(geval=naam):
                self.assertFalse(structuur_ongewijzigd(recept, self.tenant, r, k))

    def test_alleen_een_andere_invoerstand_is_geen_wijziging(self) -> None:
        recept = self.vormen["01_pct"]
        regels, koppels = invoer(recept)
        regels = [_met(r, input_mode="gram") for r in regels]
        self.assertTrue(structuur_ongewijzigd(recept, self.tenant, regels, koppels))

    def test_ongewijzigd_opslaan_leidt_geen_percentage_af(self) -> None:
        """Vast koppel in een deeg met meel: tot 5 dec werd het bij elke opslag een percentage."""
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        voor, weegt = staat(recept), productie(recept)
        self._opslaan(recept, *invoer(recept))
        self.assertEqual(staat(recept), voor)
        self.assertEqual(productie(recept), weegt)
        self.assertIsNone(RecipeComposition.objects.get(parent_recipe=recept).percentage)

    def test_met_ook_ongewijzigd_leidt_de_opslag_wel_af(self) -> None:
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        self._opslaan(recept, *invoer(recept), ook_ongewijzigd=True)
        self.assertIsNotNone(RecipeComposition.objects.get(parent_recipe=recept).percentage)

    def test_variant_houdt_zijn_invoerstand(self) -> None:
        recept = self.vormen["31_variant_pct"]
        self.assertEqual(recept.input_mode, "pct")
        self._opslaan(recept, *invoer(recept), input_mode="gram")
        recept.refresh_from_db()
        self.assertEqual(recept.input_mode, "pct")

    def test_gewoon_recept_neemt_een_andere_invoerstand_wel_over(self) -> None:
        recept = self.vormen["01_pct"]
        self._opslaan(recept, *invoer(recept), input_mode="gram")
        recept.refresh_from_db()
        self.assertEqual(recept.input_mode, "gram")

    def test_onaangeraakte_regel_houdt_zijn_invoerstand_bij_een_wijziging_elders(self) -> None:
        recept = self.vormen["01_pct"]
        regels, koppels = invoer(recept)
        regels = [_met(r, input_mode="gram") for r in regels]
        regels[1] = _met(regels[1], percentage=D("70"))
        self._opslaan(recept, regels, koppels)
        standen = list(
            RecipeIngredient.objects.filter(recipe=recept)
            .order_by("display_order")
            .values_list("ingredient__name", "input_mode", "percentage")
        )
        self.assertEqual(standen[0][1], "pct")  # bloem: niet aangeraakt
        # P1 (R6e): een procentregel bewaart alleen zijn percentage; de gram veranderde niet, dus
        # leidt het percentage (G4) en is de invoerstand "pct".
        self.assertEqual(standen[1][1:], ("pct", D("70")))
        self.assertEqual(standen[2][1], "pct")

    def test_behoud_invoerstand_bij_een_dubbel_ingredient(self) -> None:
        recept = self.vormen["05_dubbel_pct"]
        rijen = list(recept.recipe_ingredients.order_by("display_order"))
        gewenst = [
            GewensteRegel(
                ingredient_id=r.ingredient_id,
                percentage=r.percentage,
                amount_grams=r.amount_grams,
                input_mode="gram",
                is_flour=r.is_flour,
                display_order=r.display_order,
            )
            for r in rijen
        ]
        self.assertEqual({g.input_mode for g in behoud_invoerstand(recept, gewenst)}, {"pct"})


def _met(obj: Any, **velden: Any) -> Any:
    from dataclasses import replace

    return replace(obj, **velden)


class MeelBovenaanTests(MadeFlowTestCase):
    def test_meel_bovenaan_zetten_is_geen_wijziging_maar_verslepen_wel(self) -> None:
        from recipes.models import Ingredient

        recept = Recipe.objects.create(tenant=self.tenant, name="Koek", input_mode="gram")
        namen = [("Suiker k", "58", False), ("Boter k", "54", False), ("Bloem k", "100", True)]
        for volgorde, (naam, pct, meel) in enumerate(namen):
            ing = Ingredient.objects.create(
                tenant=self.tenant, name=naam, category="bloem" if meel else "overig"
            )
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ing,
                percentage=D(pct),
                is_flour=meel,
                display_order=volgorde,
            )

        def regels(volgorde: list[str]) -> list[IngredientInput]:
            bij = {n: (p, m) for n, p, m in namen}
            return [
                IngredientInput(n, percentage=D(bij[n][0]), is_flour=bij[n][1], display_order=i)
                for i, n in enumerate(volgorde)
            ]

        scherm = regels(["Bloem k", "Suiker k", "Boter k"])  # zo toont en stuurt het scherm
        self.assertTrue(structuur_ongewijzigd(recept, self.tenant, scherm, []))
        versleept = regels(["Bloem k", "Boter k", "Suiker k"])
        self.assertFalse(structuur_ongewijzigd(recept, self.tenant, versleept, []))


class AlleenGewichtTeruggestuurdTests(MadeFlowTestCase):
    def test_koppel_met_percentage_en_gewicht_dat_alleen_als_gewicht_terugkomt(self) -> None:
        vormen = bouw_vormen(self.tenant)
        recept = vormen["02_gram_met_pct"]
        kind = vormen["04_zonder_bloem"]
        RecipeComposition.objects.create(
            parent_recipe=recept,
            child_recipe=kind,
            role="voorbereiding",
            percentage=D("36"),
            amount_grams=D("180"),
            display_order=5,
        )
        regels, koppels = invoer(recept)
        alleen_gewicht = [_met(koppels[0], percentage=None)]
        self.assertTrue(structuur_ongewijzigd(recept, self.tenant, regels, alleen_gewicht))
        ander_gewicht = [_met(koppels[0], percentage=None, amount_grams=D("200"))]
        self.assertFalse(structuur_ongewijzigd(recept, self.tenant, regels, ander_gewicht))
        zonder_iets = [_met(koppels[0], percentage=None, amount_grams=None)]
        self.assertFalse(structuur_ongewijzigd(recept, self.tenant, regels, zonder_iets))


class KoppelBlijftGewichtTests(MadeFlowTestCase):
    """Een koppeling op vast gewicht in een procentdeeg wordt bij een wijziging elders een
    percentage van het meel dat productie nu afweegt (besluit productowner 5 dec 2026, 1a), niet van
    het meelgewicht dat in de database staat (dat maakte er eerder een veelvoud van)."""

    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def _wijzig_water(self, recept: Recipe, **extra: Any) -> None:
        regels, koppels = invoer(recept)
        regels[1] = _met(regels[1], percentage=D("70"), amount_grams=D("350"))
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name=recept.name,
            ingredient_inputs=regels,
            component_inputs=koppels,
            input_mode=recept.input_mode,
            loaded_updated_at=recept.updated_at,
            actor=self.user,
            **extra,
        )

    def test_gewijzigd_koppelgewicht_wordt_wel_afgeleid(self) -> None:
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        regels, koppels = invoer(recept)
        koppels = [_met(koppels[0], amount_grams=D("200"))]
        update_recipe_structure(
            recipe=recept,
            tenant=self.tenant,
            name=recept.name,
            ingredient_inputs=regels,
            component_inputs=koppels,
            input_mode=recept.input_mode,
            loaded_updated_at=recept.updated_at,
            actor=self.user,
        )
        koppeling = RecipeComposition.objects.get(parent_recipe=recept)
        self.assertEqual(koppeling.percentage, D("40.0000"))  # 200 g op 500 g meel

    def test_herstel_leidt_wel_alles_af(self) -> None:
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        self._wijzig_water(recept, ook_ongewijzigd=True)
        self.assertIsNotNone(RecipeComposition.objects.get(parent_recipe=recept).percentage)
