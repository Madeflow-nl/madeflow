"""Tests voor de parse-service (COMMIT_5b): golden-fixture + eigen-laag-validatie.

De Claude-client wordt gemockt met een vaste respons; de echte API wordt nooit
geraakt. De golden (`golden_zaterdag.json`) legt de verwachte extractie vast: de
test faalt als de mapping/validatie afwijkt van de bevroren waarheid.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any
from unittest import mock

from django.test import SimpleTestCase

from recipes.services.recipe_import.ingest import NormalizedInput
from recipes.services.recipe_import.parse import _build_ingredient, parse
from recipes.services.recipe_import.schema import CONFIDENCE_LEVELS, ParseError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "recepten_import"
GOLDEN: dict[str, Any] = json.loads((FIXTURES / "golden_zaterdag.json").read_text())


class _FakeClient:
    """Mockbare parse-client die een vaste respons teruggeeft (geen netwerk)."""

    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        return self._response


def _excel_input() -> NormalizedInput:
    return NormalizedInput(kind="excel", payload="platte zaterdag-excel")


class ParseGoldenTests(SimpleTestCase):
    def test_golden_8_recepten_3_voordegen(self) -> None:
        result = parse(_excel_input(), client=_FakeClient(GOLDEN))

        self.assertEqual(len(result.recipes), 8)
        self.assertEqual(len(result.components), 3)

    def test_golden_bloem_basis_telt_op_tot_100(self) -> None:
        result = parse(_excel_input(), client=_FakeClient(GOLDEN))

        levain = next(r for r in result.recipes if r.name == "Wit desembrood")
        flour_sum = sum(i.percentage or 0 for i in levain.ingredients if i.is_flour)
        self.assertEqual(flour_sum, 100)
        zout = next(i for i in levain.ingredients if i.ingredient_name == "Zout")
        self.assertEqual(zout.percentage, 2.4)

    def test_golden_voordegen_en_koppelingen(self) -> None:
        result = parse(_excel_input(), client=_FakeClient(GOLDEN))

        self.assertIn("Roggedesem", {c.name for c in result.components})
        pain = next(r for r in result.recipes if r.name == "Grijsbrood")
        self.assertEqual(pain.components[0].child_name, "Voordeeg grijs")

    def test_conventie_velden_gelezen(self) -> None:
        # COMMIT_4: de gedetecteerde conventie wordt vastgelegd (nog niet toegepast).
        raw = copy.deepcopy(GOLDEN)
        first_raw = raw["recipes"][0]
        first_raw["flour_basis"] = "total_flour"
        first_raw["recipe_type"] = "dough"
        first_raw["convention_note"] = "% op totaalmeel"

        result = parse(_excel_input(), client=_FakeClient(raw))
        first = result.recipes[0]
        self.assertEqual(first.flour_basis, "total_flour")
        self.assertEqual(first.recipe_type, "dough")
        self.assertEqual(first.convention_note, "% op totaalmeel")

    def test_ongeldige_conventie_valt_terug_op_none(self) -> None:
        raw = copy.deepcopy(GOLDEN)
        raw["recipes"][0]["flour_basis"] = "verzonnen"

        result = parse(_excel_input(), client=_FakeClient(raw))
        self.assertIsNone(result.recipes[0].flour_basis)

    def test_bereidingsstappen_en_notities_gelezen(self) -> None:
        # COMMIT_5: de methode-stappen + de notities/tips van de bakker worden bewaard.
        result = parse(_excel_input(), client=_FakeClient(GOLDEN))

        levain = next(r for r in result.recipes if r.name == "Wit desembrood")
        self.assertEqual(len(levain.preparation_steps), 4)
        self.assertEqual(
            levain.preparation_steps[0], "Meng bloem en water en laat 30 minuten rusten"
        )
        self.assertIn("Voorbeeldrecept", levain.notes)

    def test_geen_notities_valt_terug_op_lege_string(self) -> None:
        # Een recept zonder notes-veld in de bron levert "" (geen None, geen crash).
        zemelen = next(r for r in parse(_excel_input(), client=_FakeClient(GOLDEN)).recipes)
        self.assertEqual(zemelen.notes, "")

    def test_elk_getal_heeft_source_text_en_confidence(self) -> None:
        result = parse(_excel_input(), client=_FakeClient(GOLDEN))

        for recipe in result.recipes + result.components:
            for ingredient in recipe.ingredients:
                self.assertTrue(ingredient.source_text)
                self.assertIn(ingredient.confidence, CONFIDENCE_LEVELS)


class ParseValidationTests(SimpleTestCase):
    def _golden_with(self, mutate: Any) -> dict[str, Any]:
        data = copy.deepcopy(GOLDEN)
        mutate(data)
        return data

    def test_negatief_percentage_afgekeurd(self) -> None:
        def mutate(d: dict[str, Any]) -> None:
            d["recipes"][0]["ingredients"][0]["percentage"] = -5

        with self.assertRaises(ParseError):
            parse(_excel_input(), client=_FakeClient(self._golden_with(mutate)))

    def test_ontbrekend_source_text_afgekeurd(self) -> None:
        def mutate(d: dict[str, Any]) -> None:
            d["recipes"][0]["ingredients"][0]["source_text"] = ""

        with self.assertRaises(ParseError):
            parse(_excel_input(), client=_FakeClient(self._golden_with(mutate)))

    def test_geen_percentage_en_geen_grammen_behouden_onzeker(self) -> None:
        # COMMIT_2: een niet-meetbaar ingredient (geen % en geen grammen, bv. "een
        # snufje") laat de import NIET meer falen - het wordt behouden en als onzeker
        # gemarkeerd zodat de mens het in de review aanvult.
        def mutate(d: dict[str, Any]) -> None:
            ingredient = d["recipes"][0]["ingredients"][0]
            ingredient["percentage"] = None
            ingredient["amount_grams"] = None

        result = parse(_excel_input(), client=_FakeClient(self._golden_with(mutate)))
        ing = result.recipes[0].ingredients[0]
        self.assertIsNone(ing.percentage)
        self.assertIsNone(ing.amount_grams)
        self.assertEqual(ing.confidence, "onzeker")

    def test_parse_fail_closed_zonder_key(self) -> None:
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}, clear=False):
            with self.assertRaises(ParseError):
                parse(_excel_input())


class IngredientRoleTests(SimpleTestCase):
    """De ingredient-rol (COMMIT_3) stuurt is_flour; role-loze input valt terug."""

    def _raw(self, **over: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "ingredient_name": "X",
            "percentage": 50,
            "amount_grams": None,
            "unit": None,
            "is_flour": False,
            "source_text": "X 50",
            "confidence": "hoog",
        }
        base.update(over)
        return base

    def test_role_flour_zet_is_flour(self) -> None:
        ing = _build_ingredient(self._raw(role="flour"))
        self.assertEqual(ing.role, "flour")
        self.assertTrue(ing.is_flour)

    def test_role_niet_flour_geen_is_flour(self) -> None:
        for role in ("liquid", "salt", "leaven", "inclusion", "fat", "other"):
            ing = _build_ingredient(self._raw(role=role))
            self.assertEqual(ing.role, role, role)
            self.assertFalse(ing.is_flour, role)

    def test_onbekende_role_valt_terug_op_is_flour(self) -> None:
        # Ongeldige rol -> afgeleid uit is_flour (fail-safe).
        ing = _build_ingredient(self._raw(role="bloem", is_flour=True))
        self.assertEqual(ing.role, "flour")
        self.assertTrue(ing.is_flour)

    def test_role_loos_afgeleid_uit_is_flour(self) -> None:
        # Geen role-veld (oudere/golden input) -> afgeleid; backward-compat.
        self.assertEqual(_build_ingredient(self._raw(is_flour=True)).role, "flour")
        self.assertEqual(_build_ingredient(self._raw(is_flour=False)).role, "other")
