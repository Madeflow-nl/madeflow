"""Tests voor de calc-koppeling in de review (COMMIT_1 review-v2).

De eigen adapter `review_calc` zet een raw_parse-recept (puur, geen DB) naar de pure
gram-engine, zodat `build_review` per recept CONSISTENTE waarden levert: per-regel
grammen + %, totale bloem en voordeeg-%. Dekt: gram-recept met voordeeg geeft
voordeeg-% > 0 + herrekende grammen/%; pct-only crasht niet en houdt % als bron; en
`build_review` doet geen extra queries door de calc (vangnet tegen N+1).
"""

from __future__ import annotations

from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.models_import import RecipeImport
from recipes.services.recipe_import import review_calc
from recipes.services.recipe_import.review import build_review


def _ing(
    name: str,
    *,
    grams: float | None = None,
    pct: float | None = None,
    is_flour: bool = False,
    role: str = "other",
) -> dict[str, Any]:
    return {
        "ingredient_name": name,
        "percentage": pct,
        "amount_grams": grams,
        "unit": "g" if grams is not None else None,
        "is_flour": is_flour,
        "role": role,
        "source_text": name,
        "confidence": "hoog",
    }


def _recipe(
    name: str, ingredients: list[dict[str, Any]], components: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        "name": name,
        "total_pct": None,
        "confidence": "hoog",
        "source_cells": None,
        "ingredients": ingredients,
        "components": components or [],
        "preparation_steps": [],
        "sanity": None,
        "role": None,
    }


class ReviewCalcComputeTests(MadeFlowTestCase):
    """De pure adapter zelf (geen DB nodig, maar we erven de tenant-basis voor de stijl)."""

    def test_gram_recept_met_voordeeg_geeft_voordeeg_pct(self) -> None:
        # Hoofddeeg 1000 g bloem; voordeeg met 200 g bloem -> totale bloem 1200,
        # voordeeg-% = 200 / 1200 = 16,7%.
        levain = _recipe(
            "Levain",
            [_ing("Roggemeel", grams=200, is_flour=True), _ing("Water", grams=200, role="liquid")],
        )
        brood = _recipe(
            "Desembrood",
            [
                _ing("Tarwebloem", grams=1000, is_flour=True),
                _ing("Water", grams=650, role="liquid"),
            ],
            components=[{"child_name": "Levain", "role": "voorbereiding"}],
        )

        result = review_calc.compute(brood, {"Levain": levain})

        self.assertAlmostEqual(result["total_flour"], 1200.0, places=1)
        self.assertIsNotNone(result["prefermented_pct"])
        self.assertAlmostEqual(result["prefermented_pct"], 16.7, places=1)

    def test_gram_recept_herrekent_per_regel_grammen_en_pct(self) -> None:
        brood = _recipe(
            "Brood",
            [_ing("Bloem", grams=1000, is_flour=True), _ing("Water", grams=600, role="liquid")],
        )

        result = review_calc.compute(brood, {})

        # Grammen blijven de parse-waarheid (schaal 1); % wordt afgeleid t.o.v. de bloem.
        self.assertEqual(result["lines"][0], {"grams": 1000.0, "pct": 100.0})
        self.assertEqual(result["lines"][1], {"grams": 600.0, "pct": 60.0})

    def test_pct_only_crasht_niet_en_houdt_pct(self) -> None:
        # Geen grammen: % blijft de bron, geen crash; voordeeg-% None (geen voordeeg).
        brood = _recipe(
            "Pctbrood",
            [_ing("Bloem", pct=100, is_flour=True), _ing("Water", pct=65, role="liquid")],
        )

        result = review_calc.compute(brood, {})

        self.assertEqual(result["lines"][0]["pct"], 100.0)
        self.assertEqual(result["lines"][1]["pct"], 65.0)
        self.assertIsNone(result["prefermented_pct"])

    def test_geen_bloem_geeft_geen_voordeeg_pct_of_hydratatie(self) -> None:
        result = review_calc.compute(_recipe("Leeg", []), {})
        self.assertEqual(result["lines"], [])
        self.assertIsNone(result["prefermented_pct"])
        self.assertIsNone(result["hydration"])


class BuildReviewCalcTests(MadeFlowTestCase):
    """De calc-waarden komen via build_review mee, zonder extra queries (geen N+1)."""

    def _imp(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def _raw(self, n_recipes: int) -> dict[str, Any]:
        levain = _recipe(
            "Levain",
            [_ing("Roggemeel", grams=200, is_flour=True), _ing("Water", grams=200, role="liquid")],
        )
        recipes = [
            _recipe(
                f"Brood {i}",
                [_ing("Bloem", grams=1000, is_flour=True), _ing("Water", grams=650, role="liquid")],
                components=[{"child_name": "Levain", "role": "voorbereiding"}],
            )
            for i in range(n_recipes)
        ]
        return {"recipes": recipes, "components": [levain], "children": [], "flags": []}

    def test_build_review_levert_calc_per_recept(self) -> None:
        review = build_review(self._imp(self._raw(1)))
        calc = review["recipes"][0]["calc"]
        self.assertAlmostEqual(calc["total_flour"], 1200.0, places=1)
        self.assertAlmostEqual(calc["prefermented_pct"], 16.7, places=1)
        self.assertEqual(calc["lines"][0], {"grams": 1000.0, "pct": 100.0})

    def test_build_review_calc_doet_geen_extra_queries(self) -> None:
        # De calc is puur (geen DB); de query-telling mag NIET met het aantal recepten
        # meegroeien. build_review = 4 basis (bestaande recept-namen + ingredient-suggesties
        # + conventie-profiel + golden-bibliotheek) + 1 inhoud-toets (ingredienten per
        # bestaand recept, gebatcht) + 3 structuur-match (FASE 2: actieve recepten +
        # ingredienten + composities, gebatcht) = 8, zowel bij 1 als bij 5 recepten.
        imp_1 = self._imp(self._raw(1))
        imp_5 = self._imp(self._raw(5))
        with self.assertNumQueries(8):
            build_review(imp_1)
        with self.assertNumQueries(8):
            build_review(imp_5)

    def test_geen_calc_query_bij_naam_conflict(self) -> None:
        # Een bestaand recept (naam-conflict) verandert de query-telling niet: nog steeds
        # alleen de bestaande-namen-/ingredient-/conventie-queries, de calc voegt niets toe.
        Recipe.objects.create(tenant=self.tenant, name="Brood 0")
        imp = self._imp(self._raw(1))
        with self.assertNumQueries(8):  # 4 basis + 1 inhoud-toets + 3 structuur-match (gebatcht)
            review = build_review(imp)
        self.assertTrue(review["recipes"][0]["name_conflict"])
