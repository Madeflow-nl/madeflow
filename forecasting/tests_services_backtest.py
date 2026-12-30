"""Tests voor de pinball/quantile-loss in de backtest (B1).

Apart bestand zodat forecasting/tests_services.py onder de size-backstop
(ADR-0007) blijft; matcht de `tests_services*`-glob van de coverage-gate.
"""

from __future__ import annotations

from datetime import date, timedelta

from core.test_base import MadeFlowTestCase
from forecasting.models import Demand
from forecasting.services.backtest import DEFAULT_PINBALL_TAU, _pinball, run_backtest
from forecasting.services.quantile_baseline import MODEL_VERSION_V2


class PinballLossTests(MadeFlowTestCase):
    """De pinball-formule zelf, op gefabriceerde voorbeelden."""

    def test_onder_voorspellen_weegt_zwaarder_dan_over(self) -> None:
        # tau=0,8: onder-voorspellen (a>p) kost 0,8*verschil, over kost 0,2*verschil.
        self.assertEqual(_pinball([10.0], [15.0], 0.8), 4.0)  # 5 te weinig -> 0,8*5
        self.assertEqual(_pinball([15.0], [10.0], 0.8), 1.0)  # 5 te veel  -> 0,2*5

    def test_gemiddelde_over_meerdere_dagen(self) -> None:
        self.assertEqual(_pinball([10.0, 15.0], [15.0, 10.0], 0.8), 2.5)  # mean(4, 1)

    def test_perfecte_voorspelling_geeft_nul(self) -> None:
        self.assertEqual(_pinball([12.0, 12.0], [12.0, 12.0], 0.8), 0.0)

    def test_leeg_geeft_nul(self) -> None:
        self.assertEqual(_pinball([], [], 0.8), 0.0)


class BacktestPinballTests(MadeFlowTestCase):
    """De backtest rapporteert pinball naast MAE/MAPE, met een naive-referentie."""

    PATROON = {1: 10, 2: 12, 3: 14, 4: 20, 5: 18, 6: 40, 7: 8}  # per ISO-weekdag

    def _stationair_patroon(self, weken: int) -> None:
        start = date(2026, 1, 5)  # maandag
        rijen = [
            Demand(
                tenant=self.tenant,
                date=start + timedelta(days=week * 7 + offset),
                segment="particulier",
                product_naam="",
                qty=self.PATROON[(start + timedelta(days=week * 7 + offset)).isoweekday()],
                source="madeflow",
            )
            for week in range(weken)
            for offset in range(7)
        ]
        Demand.objects.bulk_create(rijen)

    def test_rapporteert_pinball_met_naive(self) -> None:
        self._stationair_patroon(10)
        result = run_backtest(self.tenant)
        self.assertGreater(result.n, 0)
        self.assertEqual(result.pinball_tau, DEFAULT_PINBALL_TAU)
        self.assertGreaterEqual(result.baseline_pinball, 0.0)
        self.assertGreaterEqual(result.naive_pinball, 0.0)
        self.assertIsInstance(result.beats_naive_pinball, bool)

    def test_perfect_patroon_geeft_lage_baseline_pinball(self) -> None:
        self._stationair_patroon(10)
        result = run_backtest(self.tenant)
        self.assertLess(result.baseline_pinball, 1.0)

    def test_eigen_tau_wordt_gebruikt(self) -> None:
        self._stationair_patroon(10)
        result = run_backtest(self.tenant, pinball_tau=0.5)
        self.assertEqual(result.pinball_tau, 0.5)

    def test_geen_historie_geeft_nul_zonder_crash(self) -> None:
        result = run_backtest(self.tenant)
        self.assertEqual(result.n, 0)
        self.assertEqual(result.baseline_pinball, 0.0)
        self.assertFalse(result.beats_naive_pinball)
        self.assertEqual(result.pinball_tau, DEFAULT_PINBALL_TAU)

    def test_v2_backtest_op_perfect_patroon(self) -> None:
        # De quantiel-motor (v2, mediaan) moet een exact herhalend weekpatroon scherp
        # voorspellen -> lage pinball. Bevestigt dat de A/B-backtest voor v2 werkt.
        self._stationair_patroon(10)
        v2 = run_backtest(self.tenant, model_version=MODEL_VERSION_V2, quantile=0.5)
        self.assertGreater(v2.n, 0)
        self.assertLess(v2.baseline_pinball, 1.0)
