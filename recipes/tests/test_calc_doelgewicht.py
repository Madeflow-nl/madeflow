"""De rekenmotor rekent naar een doelgewicht deeg (COMMIT_4, PLAN_RECEPT_BATCHGEWICHT).

Een kuip van 50 kg is geen heel aantal broden van 800 g (54,35 stuks). Zonder doelgewicht kon de
motor alleen aantal x stuksgewicht x verlies halen: 49.680 g bij 54 stuks, 50.600 g bij 55.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.engine import calculate_components, doelgewicht
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.types import RecipePayload
from recipes.tests.calc_helpers import grams_by_name
from recipes.tests.calc_helpers import make_ingredient as _ing
from recipes.tests.calc_helpers import make_payload as _payload


def _brood(quantity: int = 1) -> RecipePayload:
    return _payload(
        quantity=quantity,
        piece_weight="800",
        production_loss="15",
        ingredients=(
            _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
            _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            _ing("Zout", ingredient_id=3, pct="2"),
        ),
    )


class DoelgewichtMotorTests(SimpleTestCase):
    def test_zonder_doel_is_het_aantal_keer_stuksgewicht_keer_verlies(self) -> None:
        payload = _brood(quantity=54)
        # 54 x 800 / 0,85 = 50823,53 (verlies is een percentage van het deeg).
        self.assertEqual(doelgewicht(payload), 54 * Decimal("800") * (1 / Decimal("0.85")))
        self.assertEqual(
            sum(grams_by_name(calculate_components(payload)).values()), Decimal("50823.53")
        )

    def test_met_doel_haalt_de_motor_precies_de_kuip(self) -> None:
        for doel in ("50000", "52000"):
            payload = replace(_brood(quantity=54), doel_deeg=Decimal(doel))
            totaal = sum(grams_by_name(calculate_components(payload)).values())
            # Elke regel is op 0,01 g afgerond; de som mag daardoor een cent schelen.
            self.assertLessEqual(abs(totaal - Decimal(doel)), Decimal("0.02"), doel)

    def test_met_doel_blijven_de_verhoudingen_gelijk(self) -> None:
        grammen = grams_by_name(calculate_components(replace(_brood(), doel_deeg=Decimal("50100"))))
        self.assertEqual(grammen["Bloem"], Decimal("30000.00"))
        self.assertEqual(grammen["Water"], Decimal("19500.00"))
        self.assertEqual(grammen["Zout"], Decimal("600.00"))

    def test_volledig_resultaat_rekent_per_stuk_met_het_echte_aantal(self) -> None:
        """50.000 g is 54,35 broden; de opbrengst per stuk blijft het stuksgewicht, niet 50.000 / 54."""
        resultaat = compute_full_result(replace(_brood(quantity=54), doel_deeg=Decimal("50000")))
        self.assertEqual(resultaat.total_dough_weight, Decimal("50000.00"))
        # Opbrengst = doel / verliesfactor (R7b): per stuk het stuksgewicht (was 920 = 800 x 1,15).
        self.assertEqual(resultaat.expected_yield_per_piece, Decimal("800.00"))

    def test_volledig_resultaat_zonder_doel_is_ongewijzigd(self) -> None:
        resultaat = compute_full_result(_brood(quantity=54))
        self.assertEqual(resultaat.total_dough_weight, Decimal("50823.53"))  # 54 x 800 / 0,85
        # Opbrengst = doel / verliesfactor (R7b): per stuk het stuksgewicht.
        self.assertEqual(resultaat.expected_yield_per_piece, Decimal("800.00"))
