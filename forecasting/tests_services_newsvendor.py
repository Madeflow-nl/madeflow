"""Tests voor de newsvendor-output (B3): kritieke fractie + bak-quantiel in v2.

De CF-formule + default-haak (puur), plus de inbouw in build_baseline-v2: P80
i.p.v. mediaan, hoger service-level = hoger bak-aantal, band als quantielen die het
punt omvatten. Apart bestand (size-backstop ADR-0007); matcht de `tests_services*`-glob.
"""

from __future__ import annotations

from datetime import date, timedelta

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from forecasting.models import DailyForecast, Demand
from forecasting.services.baseline import build_baseline
from forecasting.services.newsvendor import (
    SERVICE_LEVEL_DEFAULT,
    bake_quantile,
    critical_fraction,
)
from forecasting.services.quantile_baseline import MODEL_VERSION_V2
from orders.models.location import PickupLocation


class NewsvendorTests(SimpleTestCase):
    def test_critical_fraction_uit_marge(self) -> None:
        # Restwaarde 0: CF = marge / (marge + dervingskosten).
        self.assertAlmostEqual(critical_fraction(4.0, 1.0), 0.8)
        self.assertAlmostEqual(critical_fraction(9.0, 1.0), 0.9)

    def test_cf_failsafe_bij_nul_noemer(self) -> None:
        self.assertEqual(critical_fraction(0.0, 0.0), SERVICE_LEVEL_DEFAULT)

    def test_bake_quantile_is_de_default(self) -> None:
        # Override-haak is nog leeg -> altijd de tenant-brede default (P80).
        self.assertEqual(bake_quantile(), SERVICE_LEVEL_DEFAULT)


class BaselineV3Tests(MadeFlowTestCase):
    """v2 bakt op de newsvendor-fractie (P80), met een quantiel-band."""

    def setUp(self) -> None:
        super().setUp()
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        # Zaterdagen met spreiding, zodat P50/P80/P90 uit elkaar liggen.
        start = date(2026, 1, 3)  # zaterdag
        waarden = [20, 25, 30, 35, 40, 45, 50, 55]
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=start + timedelta(weeks=i),
                segment="particulier",
                product_naam="",
                qty=qty,
                source="madeflow",
            )
            for i, qty in enumerate(waarden)
        )
        self.horizon = [date(2026, 5, 2)]  # toekomstige zaterdag
        self.ref = date(2026, 3, 1)

    def _qty(self, quantile: float) -> float:
        build_baseline(
            self.tenant,
            self.horizon,
            reference_date=self.ref,
            model_version=MODEL_VERSION_V2,
            quantile=quantile,
        )
        rij = DailyForecast.objects.get(
            tenant=self.tenant,
            date=self.horizon[0],
            segment="particulier",
            model_version=MODEL_VERSION_V2,
        )
        return rij.predicted_qty

    def test_p80_hoger_dan_mediaan(self) -> None:
        self.assertGreater(self._qty(0.8), self._qty(0.5))

    def test_hoger_service_level_hoger_bak_aantal(self) -> None:
        self.assertGreaterEqual(self._qty(0.9), self._qty(0.8))

    def test_band_omvat_het_bak_punt(self) -> None:
        build_baseline(
            self.tenant, self.horizon, reference_date=self.ref, model_version=MODEL_VERSION_V2
        )
        rij = DailyForecast.objects.get(
            tenant=self.tenant,
            date=self.horizon[0],
            segment="particulier",
            model_version=MODEL_VERSION_V2,
        )
        self.assertLessEqual(rij.predicted_low, rij.predicted_qty)
        self.assertGreaterEqual(rij.predicted_high, rij.predicted_qty)
        self.assertLess(rij.predicted_low, rij.predicted_high)

    def test_default_is_p80(self) -> None:
        # De v2-default (zonder expliciete quantile) is de newsvendor-fractie P80.
        build_baseline(
            self.tenant, self.horizon, reference_date=self.ref, model_version=MODEL_VERSION_V2
        )
        default_qty = DailyForecast.objects.get(
            tenant=self.tenant,
            date=self.horizon[0],
            segment="particulier",
            model_version=MODEL_VERSION_V2,
        ).predicted_qty
        self.assertEqual(default_qty, self._qty(SERVICE_LEVEL_DEFAULT))
