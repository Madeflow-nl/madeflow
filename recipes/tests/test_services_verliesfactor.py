"""Eén verliesfactor en één opbrengstformule (R7b, PLAN_RECEPT_EEN_REKENBRON).

Deeg = opbrengst x verliesfactor; de opbrengst is daar de inverse van. Eerder rekende de motor de
opbrengst als doel x (1 - bakverlies): bij een bestelling kwam per stuk dan niet het stuksgewicht
terug (vondst `integrations.py:81` in het plan).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.engine import doelgewicht
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.types import RecipePayload
from recipes.services.calc.verlies import opbrengst, verliesfactor
from recipes.tests.calc_helpers import make_ingredient as _ing
from recipes.tests.calc_helpers import make_payload as _payload


def _brood(*, quantity: int = 10, productie: str = "0", bak: str = "10") -> RecipePayload:
    return _payload(
        quantity=quantity,
        piece_weight="800",
        production_loss=productie,
        bake_loss=bak,
        ingredients=(
            _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="meel"),
            _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            _ing("Zout", ingredient_id=3, pct="2"),
        ),
    )


class VerliesfactorTests(SimpleTestCase):
    def test_verliesfactor_is_het_product_van_beide_verliezen(self) -> None:
        # Verlies is een percentage van het deeg (besluit productowner 10 dec 2026).
        self.assertEqual(
            verliesfactor(Decimal("10"), Decimal("10")), 1 / (Decimal("0.90") * Decimal("0.90"))
        )
        self.assertEqual(verliesfactor(Decimal("0"), Decimal("0")), Decimal("1"))
        self.assertEqual(verliesfactor(Decimal("5"), Decimal("0")), 1 / Decimal("0.95"))

    def test_opbrengst_is_doel_gedeeld_door_verliesfactor(self) -> None:
        # 1000 g deeg x 0,90 x 0,90 = 810 g.
        self.assertEqual(
            opbrengst(Decimal("1000"), Decimal("10"), Decimal("10")).quantize(Decimal("0.01")),
            Decimal("810.00"),
        )

    def test_verlies_van_honderd_procent_of_meer_weigert(self) -> None:
        for productie, bak in (("100", "0"), ("0", "100"), ("150", "150")):
            with self.assertRaises(ValueError, msg=(productie, bak)):
                opbrengst(Decimal("1000"), Decimal(productie), Decimal(bak))

    def test_motor_doelgewicht_gebruikt_dezelfde_factor(self) -> None:
        payload = _brood(productie="3", bak="12")
        self.assertEqual(
            doelgewicht(payload),
            Decimal(10) * Decimal("800") * verliesfactor(Decimal("3"), Decimal("12")),
        )


class OpbrengstInDeMotorTests(SimpleTestCase):
    def test_bij_een_bestelling_is_de_opbrengst_per_stuk_het_stuksgewicht(self) -> None:
        for productie, bak in (("0", "10"), ("15", "0"), ("3", "12"), ("0", "0")):
            resultaat = compute_full_result(_brood(productie=productie, bak=bak))
            self.assertEqual(
                resultaat.expected_yield_per_piece, Decimal("800.00"), (productie, bak)
            )
            self.assertEqual(resultaat.expected_yield, Decimal("8000.00"), (productie, bak))

    def test_tien_procent_bakverlies_oud_tegen_nieuw(self) -> None:
        """Vondst uit het plan: 10 % bakverlies gaf 1 % te weinig opbrengst. Sinds verlies een
        percentage van het deeg is (10 dec 2026) geeft doel x (1 - bakverlies) precies de opbrengst:
        8000 / 0,90 = 8888,89 g deeg, x 0,90 = 8000 g."""
        resultaat = compute_full_result(_brood(bak="10"))
        doel = resultaat.total_dough_weight
        self.assertEqual(doel, Decimal("8888.89"))
        oud = doel * (1 - Decimal("10") / 100)
        self.assertEqual(oud, Decimal("8000.001"))
        self.assertEqual(resultaat.expected_yield, Decimal("8000.00"))
        self.assertEqual(
            (resultaat.expected_yield / oud).quantize(Decimal("0.0001")), Decimal("1.0000")
        )

    def test_met_doelgewicht_is_de_opbrengst_het_doel_zonder_verlies(self) -> None:
        # 11000 g deeg x 0,90 = 9900 g; 11000 / (800 / 0,90) = 12,375 stuks van 800 g.
        resultaat = compute_full_result(replace(_brood(bak="10"), doel_deeg=Decimal("11000")))
        self.assertEqual(resultaat.expected_yield, Decimal("9900.00"))
        self.assertEqual(resultaat.expected_yield_per_piece, Decimal("800.00"))

    def test_verlies_van_honderd_procent_is_niet_door_te_rekenen(self) -> None:
        """Verlies is een percentage van het deeg (10 dec 2026): bij 100 % blijft er niets over.
        De motor weigert (ValueError, het werkvel meldt het recept); de invoer laat het niet toe."""
        with self.assertRaises(ValueError):
            compute_full_result(_brood(bak="100"))
