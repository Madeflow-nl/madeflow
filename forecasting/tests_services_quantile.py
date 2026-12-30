"""Tests voor de quantiel-motor baseline-v2 (B2).

De motor zelf (weekdagvorm, recency, fail-safe) plus de inbouw in build_baseline
(v2 naast v1). Apart bestand zodat forecasting/tests_services.py onder de
size-backstop (ADR-0007) blijft; matcht de `tests_services*`-glob.
"""

from __future__ import annotations

from datetime import date, timedelta

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from forecasting.models import DailyForecast, Demand
from forecasting.services.baseline import MODEL_VERSION, build_baseline
from forecasting.services.quantile_baseline import (
    MODEL_VERSION_V2,
    fit_quantile_model,
    weekday_quantile,
)
from orders.models.location import PickupLocation


def _weekly(start: date, n: int, qty: float) -> dict[date, float]:
    return {start + timedelta(weeks=i): qty for i in range(n)}


class QuantileMotorTests(SimpleTestCase):
    """Puur-functioneel: geen DB nodig voor de motor-wiskunde."""

    ZATERDAG = date(2026, 1, 3)  # ISO-weekdag 6
    DONDERDAG = date(2026, 1, 1)  # ISO-weekdag 4
    REF = date(2026, 2, 1)

    def test_quantiel_geeft_de_weekdagvorm_terug(self) -> None:
        serie = {**_weekly(self.ZATERDAG, 4, 40), **_weekly(self.DONDERDAG, 4, 20)}
        model = fit_quantile_model(serie, self.REF)
        self.assertEqual(weekday_quantile(model, 6, 0.5), 40)  # zaterdag
        self.assertEqual(weekday_quantile(model, 4, 0.5), 20)  # donderdag

    def test_recency_trekt_naar_recent_niveau(self) -> None:
        # Oude zaterdagen 20, recente zaterdagen 40; recency laat de mediaan naar 40 leunen.
        serie = {**_weekly(date(2026, 1, 3), 4, 20), **_weekly(date(2026, 3, 7), 4, 40)}
        model = fit_quantile_model(serie, date(2026, 3, 30))
        self.assertEqual(weekday_quantile(model, 6, 0.5), 40)

    def test_dunne_weekdag_valt_terug_op_alle_dagen(self) -> None:
        # Slechts 1 zondag (weekdag 7) -> val terug op alle open dagen samen, geen crash.
        serie = {**_weekly(self.ZATERDAG, 4, 40), date(2026, 1, 4): 8.0}  # 4 jan = zondag
        model = fit_quantile_model(serie, self.REF)
        self.assertGreater(weekday_quantile(model, 7, 0.5), 0.0)

    def test_lege_historie_geeft_nul(self) -> None:
        model = fit_quantile_model({}, self.REF)
        self.assertEqual(weekday_quantile(model, 6, 0.5), 0.0)

    def test_q_wordt_geklemd(self) -> None:
        model = fit_quantile_model(_weekly(self.ZATERDAG, 4, 40), self.REF)
        self.assertEqual(weekday_quantile(model, 6, 5.0), 40)  # q>1 -> 1
        self.assertEqual(weekday_quantile(model, 6, -1.0), 40)  # q<0 -> 0


class BaselineV2IntegrationTests(MadeFlowTestCase):
    """De inbouw: v2 schrijft een eigen versie weg, met de weekdagvorm."""

    def setUp(self) -> None:
        super().setUp()
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[3, 4, 5, 6])
        zaterdagen = [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17), date(2026, 1, 24)]
        donderdagen = [date(2026, 1, 1), date(2026, 1, 8), date(2026, 1, 15), date(2026, 1, 22)]
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment="particulier",
                product_naam="",
                qty=qty,
                source="madeflow",
            )
            for dates, qty in [(zaterdagen, 40), (donderdagen, 20)]
            for d in dates
        )

    def test_v2_schrijft_eigen_versie_naast_v1(self) -> None:
        horizon = [date(2026, 4, 4)]  # zaterdag
        build_baseline(self.tenant, horizon, reference_date=date(2026, 2, 1))  # v1 (default)
        build_baseline(
            self.tenant, horizon, reference_date=date(2026, 2, 1), model_version=MODEL_VERSION_V2
        )
        self.assertTrue(
            DailyForecast.objects.filter(tenant=self.tenant, model_version=MODEL_VERSION).exists()
        )
        self.assertTrue(
            DailyForecast.objects.filter(
                tenant=self.tenant, model_version=MODEL_VERSION_V2
            ).exists()
        )

    def test_v2_reproduceert_weekdagvorm(self) -> None:
        horizon = [date(2026, 4, 2), date(2026, 4, 4)]  # donderdag, zaterdag
        build_baseline(
            self.tenant, horizon, reference_date=date(2026, 2, 1), model_version=MODEL_VERSION_V2
        )
        za = DailyForecast.objects.get(
            tenant=self.tenant,
            date=date(2026, 4, 4),
            segment="particulier",
            model_version=MODEL_VERSION_V2,
        )
        do = DailyForecast.objects.get(
            tenant=self.tenant,
            date=date(2026, 4, 2),
            segment="particulier",
            model_version=MODEL_VERSION_V2,
        )
        self.assertGreater(za.predicted_qty, do.predicted_qty)
