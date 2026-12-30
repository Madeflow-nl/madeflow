"""Tests voor de eenheid-normalisatie (units.py) + de parse-integratie.

Dekt: exacte conversie (g/kg/ml/l), ruwe huisstandaard (el/tl -> onzeker),
niet-meetbaar (kop/snufje/to_taste/tekst -> None + onzeker, geen crash), en dat de
parse een niet-meetbaar ingredient BEHOUDT (onzeker) i.p.v. de hele import te laten
falen. Pure functies -> SimpleTestCase (geen DB nodig).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import SimpleTestCase

from recipes.services.recipe_import.parse import _build_ingredient
from recipes.services.recipe_import.units import to_grams


class UnitsToGramsTests(SimpleTestCase):
    def test_exact_massa_en_volume(self) -> None:
        self.assertEqual(to_grams(3, "kg"), to_grams(3, "kg"))
        r = to_grams(3, "kg")
        self.assertEqual(r.grams, Decimal("3000.00"))
        self.assertFalse(r.onzeker)
        self.assertEqual(to_grams(2.4, "l").grams, Decimal("2400.00"))
        self.assertEqual(to_grams(500, "ml").grams, Decimal("500.00"))
        self.assertEqual(to_grams(1281, "g").grams, Decimal("1281.00"))

    def test_geen_eenheid_is_grammen(self) -> None:
        r = to_grams(250, None)
        self.assertEqual(r.grams, Decimal("250.00"))
        self.assertFalse(r.onzeker)

    def test_ruwe_huisstandaard_is_onzeker(self) -> None:
        r = to_grams(1, "el")
        self.assertEqual(r.grams, Decimal("15.00"))
        self.assertTrue(r.onzeker)  # volume-naar-massa van een vaste stof is ruw
        self.assertEqual(to_grams(2, "tl").grams, Decimal("10.00"))

    def test_niet_meetbaar_geen_grammen_wel_onzeker(self) -> None:
        for unit in ("kop", "snufje", "to_taste", "piece", "zak", "onbekend"):
            r = to_grams(1, unit)
            self.assertIsNone(r.grams, unit)
            self.assertTrue(r.onzeker, unit)

    def test_geen_getal_geen_crash(self) -> None:
        for bad in ("een snufje", None, "veel"):
            r = to_grams(bad, "g")
            self.assertIsNone(r.grams)
            self.assertTrue(r.onzeker)

    def test_niet_positief(self) -> None:
        self.assertIsNone(to_grams(0, "g").grams)
        self.assertIsNone(to_grams(-5, "g").grams)


class ParseBuildIngredientTests(SimpleTestCase):
    def _raw(self, **over: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "ingredient_name": "Bloem",
            "percentage": None,
            "amount_grams": None,
            "unit": None,
            "is_flour": True,
            "source_text": "Bloem",
            "confidence": "hoog",
        }
        base.update(over)
        return base

    def test_eenheid_genormaliseerd_naar_grammen(self) -> None:
        ing = _build_ingredient(self._raw(amount_grams=3, unit="kg", source_text="3 kg"))
        self.assertEqual(ing.amount_grams, 3000.0)
        self.assertEqual(ing.confidence, "hoog")  # exacte conversie -> niet onzeker

    def test_ruwe_eenheid_markeert_onzeker(self) -> None:
        ing = _build_ingredient(
            self._raw(ingredient_name="Zout", amount_grams=1, unit="el", source_text="1 el zout")
        )
        self.assertEqual(ing.amount_grams, 15.0)
        self.assertEqual(ing.confidence, "onzeker")

    def test_niet_meetbaar_behouden_niet_crashen(self) -> None:
        # Geen % en geen bruikbare hoeveelheid -> behouden + onzeker, GEEN ParseError.
        ing = _build_ingredient(
            self._raw(
                ingredient_name="Karwijzaad",
                amount_grams=None,
                unit="snufje",
                source_text="een snufje",
            )
        )
        self.assertIsNone(ing.amount_grams)
        self.assertEqual(ing.confidence, "onzeker")

    def test_pct_only_ongewijzigd(self) -> None:
        ing = _build_ingredient(
            self._raw(
                ingredient_name="Water", percentage=60, amount_grams=None, source_text="Water 60"
            )
        )
        self.assertEqual(ing.percentage, 60)
        self.assertIsNone(ing.amount_grams)
        self.assertEqual(ing.confidence, "hoog")  # niet onzeker gemarkeerd
