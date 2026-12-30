"""Tests voor de match/classificeer-service (COMMIT_6).

Dekt: spelvarianten samenvoegen, near-matches NIET samenvoegen (geflagd),
gedeeld kind (Levain in 7 op de zaterdag-golden), ongedefinieerde childs (de
missende-child-vlag), classificatie recept/experiment/ruis, en de sanity-checks.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.test import SimpleTestCase

from recipes.services.recipe_import.ingest import NormalizedInput
from recipes.services.recipe_import.match import (
    EXPERIMENT,
    RECIPE,
    RUIS,
    classify,
    convention_flags,
    dedup_children,
    enrich,
    normalize_name,
    run_sanity_checks,
)
from recipes.services.recipe_import.parse import parse
from recipes.services.recipe_import.schema import (
    ComponentLink,
    ParsedIngredient,
    ParsedRecipe,
    ParseResult,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "recepten_import"
GOLDEN: dict[str, Any] = json.loads((FIXTURES / "golden_zaterdag.json").read_text())


class _FakeClient:
    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        return self._response


def _ing(name: str, pct: float | None = None, *, is_flour: bool = False) -> ParsedIngredient:
    role = "flour" if is_flour else "other"
    return ParsedIngredient(name, pct, None, None, is_flour, role, f"{name} {pct}", "hoog")


def _recipe(
    name: str,
    ingredients: list[ParsedIngredient] | None = None,
    links: list[ComponentLink] | None = None,
    *,
    total_pct: float | None = None,
    role: str | None = None,
    flour_basis: str | None = None,
    recipe_type: str | None = None,
) -> ParsedRecipe:
    return ParsedRecipe(
        name=name,
        total_pct=total_pct,
        confidence="hoog",
        source_cells=None,
        ingredients=ingredients or [],
        components=links or [],
        preparation_steps=[],
        sanity=None,
        role=role,
        flour_basis=flour_basis,
        recipe_type=recipe_type,
    )


class NormalizeTests(SimpleTestCase):
    def test_spelvarianten_normaliseren_gelijk(self) -> None:
        self.assertEqual(normalize_name("Rogge desem"), "roggedesem")
        self.assertEqual(normalize_name("Roggedesem"), "roggedesem")
        self.assertEqual(normalize_name("  roggedesem "), "roggedesem")
        self.assertNotEqual(normalize_name("Volkoren speltdesem"), normalize_name("Speltdesem"))


class DedupTests(SimpleTestCase):
    def _links_to(self, *child_names: str) -> ParseResult:
        recipes = [
            _recipe(
                f"Brood {i}",
                [_ing("Tarwe bloem", 100, is_flour=True)],
                [ComponentLink(c, "voorbereiding")],
            )
            for i, c in enumerate(child_names)
        ]
        return ParseResult(recipes=recipes, components=[])

    def test_spelvarianten_samengevoegd(self) -> None:
        children, _ = dedup_children(self._links_to("Rogge desem", "Roggedesem", "roggedesem"))

        roggedesem = [c for c in children if c.normalized == "roggedesem"]
        self.assertEqual(len(roggedesem), 1)
        self.assertEqual(roggedesem[0].link_count, 3)
        self.assertEqual(set(roggedesem[0].variants), {"Rogge desem", "Roggedesem", "roggedesem"})

    def test_near_match_niet_samengevoegd_wel_geflagd(self) -> None:
        children, flags = dedup_children(self._links_to("Speltdesem", "Volkoren speltdesem"))

        normed = {c.normalized for c in children}
        self.assertIn("speltdesem", normed)
        self.assertIn("volkorenspeltdesem", normed)
        # Twee aparte childs (misbruik: NIET 1 worden) + een near-match-vlag.
        self.assertEqual(len([c for c in children if "speltdesem" in c.normalized]), 2)
        self.assertTrue(any(f.kind == "near_match" for f in flags))

    def test_gedeeld_kind_levain_7_op_zaterdag(self) -> None:
        result = parse(NormalizedInput("excel", "x"), client=_FakeClient(GOLDEN))

        enriched = enrich(result)
        levain = next(c for c in enriched.children if c.normalized == "levain")
        self.assertEqual(levain.link_count, 7)
        self.assertFalse(levain.defined)  # ongedefinieerd: de levende moeder-desem
        self.assertTrue(
            any(f.kind == "undefined_child" and f.subject == "Levain" for f in enriched.flags)
        )
        defined = {c.canonical_name for c in enriched.children if c.defined}
        self.assertEqual(defined, {"Voordeeg grijs", "Voordeeg rozijnen", "Roggedesem"})

    def test_missende_child_geflagd_gedefinieerde_niet(self) -> None:
        defined_child = _recipe(
            "Mijn voordeegje", [_ing("Water", 50), _ing("Meel", 50)], role="voorbereiding"
        )
        uses_defined = _recipe(
            "Brood",
            [_ing("Tarwe bloem", 100, is_flour=True)],
            [ComponentLink("Mijn voordeegje", "voorbereiding")],
        )
        uses_undefined = _recipe(
            "Brood2", [_ing("Tarwe bloem", 100, is_flour=True), _ing("Levain", 40)]
        )

        children, flags = dedup_children(
            ParseResult([uses_defined, uses_undefined], [defined_child])
        )

        voordeegje = next(c for c in children if c.normalized == "mijnvoordeegje")
        self.assertTrue(voordeegje.defined)
        levain = next(c for c in children if c.normalized == "levain")
        self.assertFalse(levain.defined)
        flagged = {f.subject for f in flags if f.kind == "undefined_child"}
        self.assertIn("Levain", flagged)
        self.assertNotIn("Mijn voordeegje", flagged)


class ClassifyTests(SimpleTestCase):
    def test_recept_ruis_experiment(self) -> None:
        recipes = [
            _recipe("Wit desembrood", [_ing("Tarwe bloem", 80, is_flour=True)]),
            _recipe("TRACE", [_ing("x", 1)]),
            _recipe("Kosten", [_ing("x", 1)]),
            _recipe("Leeg", []),
            _recipe("Proefbrood test", [_ing("Tarwe bloem", 100, is_flour=True)]),
        ]
        labels = classify(ParseResult(recipes, []))

        self.assertEqual(labels["Wit desembrood"], RECIPE)
        self.assertEqual(labels["TRACE"], RUIS)
        self.assertEqual(labels["Kosten"], RUIS)
        self.assertEqual(labels["Leeg"], RUIS)
        self.assertEqual(labels["Proefbrood test"], EXPERIMENT)


class SanityTests(SimpleTestCase):
    def test_bloem_niet_100_geeft_vlag(self) -> None:
        recipe = _recipe(
            "Scheef",
            [
                _ing("Bloem A", 60, is_flour=True),
                _ing("Bloem B", 30, is_flour=True),
                _ing("Water", 50),
            ],
        )
        self.assertTrue(any(f.kind == "flour_sum" for f in run_sanity_checks(recipe)))

    def test_totaal_mismatch_geeft_vlag(self) -> None:
        recipe = _recipe(
            "Mismatch", [_ing("Bloem", 100, is_flour=True), _ing("Water", 50)], total_pct=999
        )
        self.assertTrue(any(f.kind == "total_mismatch" for f in run_sanity_checks(recipe)))

    def test_kloppend_recept_geen_vlag(self) -> None:
        recipe = _recipe(
            "Goed", [_ing("Bloem", 100, is_flour=True), _ing("Water", 60)], total_pct=160
        )
        self.assertEqual(run_sanity_checks(recipe), [])


class ConventionFlagsTests(SimpleTestCase):
    """COMMIT_4: alleen ONZEKERE conventie-gevallen worden geflagd, helder gedetecteerde niet."""

    def test_onbekende_bloem_basis_geflagd(self) -> None:
        flags = convention_flags(_recipe("Ambigu", flour_basis="unknown"))
        self.assertEqual([f.kind for f in flags], ["conventie_onbekend"])

    def test_cake_type_geflagd(self) -> None:
        flags = convention_flags(_recipe("Bananenbrood", recipe_type="cake"))
        self.assertEqual([f.kind for f in flags], ["recept_type"])

    def test_heldere_conventie_geen_vlag(self) -> None:
        # main_flour/total_flour + dough zijn data voor de review, geen vlag.
        self.assertEqual(convention_flags(_recipe("Proefrecept", flour_basis="total_flour")), [])
        self.assertEqual(convention_flags(_recipe("Brood", recipe_type="dough")), [])
        self.assertEqual(convention_flags(_recipe("Leeg")), [])
