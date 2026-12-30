"""Tests voor dag-markering als uitschieter/anomalie (A5).

De service (zetten/weghalen + anomaly_dates) en de baseline-haak (een als
uitschieter gemarkeerde dag valt uit de fit-gemiddeldes). Apart bestand zodat
forecasting/tests_services.py onder de size-backstop (ADR-0007) blijft.
"""

from __future__ import annotations

from datetime import date

from core.test_base import TwoTenantTestCase
from forecasting.models import DailyForecast, Demand, Event
from forecasting.services.baseline import build_baseline
from forecasting.services.events import anomaly_dates, is_day_anomaly, set_day_anomaly
from orders.models.location import PickupLocation


class AnomalyServiceTests(TwoTenantTestCase):
    """Dag-markering als uitschieter: zetten/weghalen, anomaly_dates, scoping."""

    DAG = date(2026, 3, 7)

    def test_zetten_maakt_eendaags_anomalie_event(self) -> None:
        set_day_anomaly(tenant=self.tenant, day=self.DAG, is_anomalie=True, actor=self.user)
        event = Event.objects.get(tenant=self.tenant, is_anomalie=True)
        self.assertEqual((event.start_date, event.end_date), (self.DAG, self.DAG))

    def test_zetten_is_idempotent(self) -> None:
        set_day_anomaly(tenant=self.tenant, day=self.DAG, is_anomalie=True, actor=self.user)
        set_day_anomaly(tenant=self.tenant, day=self.DAG, is_anomalie=True, actor=self.user)
        self.assertEqual(Event.objects.filter(tenant=self.tenant, is_anomalie=True).count(), 1)

    def test_weghalen_verwijdert_de_markering(self) -> None:
        set_day_anomaly(tenant=self.tenant, day=self.DAG, is_anomalie=True, actor=self.user)
        set_day_anomaly(tenant=self.tenant, day=self.DAG, is_anomalie=False, actor=self.user)
        self.assertFalse(is_day_anomaly(self.tenant, self.DAG))

    def test_anomaly_dates_dekt_de_hele_periode(self) -> None:
        Event.objects.create(
            tenant=self.tenant,
            start_date=date(2026, 3, 5),
            end_date=date(2026, 3, 7),
            label="Meerdaagse uitschieter",
            is_anomalie=True,
        )
        self.assertEqual(
            anomaly_dates(self.tenant),
            {date(2026, 3, 5), date(2026, 3, 6), date(2026, 3, 7)},
        )

    def test_niet_anomalie_event_telt_niet_mee(self) -> None:
        Event.objects.create(
            tenant=self.tenant,
            start_date=self.DAG,
            end_date=self.DAG,
            label="Verwacht drukker",
            verwacht_effect=Event.Effect.HOGER,
            is_anomalie=False,
        )
        self.assertEqual(anomaly_dates(self.tenant), set())

    def test_tenant_scoping(self) -> None:
        set_day_anomaly(
            tenant=self.other_tenant, day=self.DAG, is_anomalie=True, actor=self.other_user
        )
        self.assertEqual(anomaly_dates(self.tenant), set())


class AnomalyBaselineTests(TwoTenantTestCase):
    """De baseline-haak: een als uitschieter gemarkeerde dag valt uit de fit."""

    def _demand(self, dates: list[date], qty: int) -> None:
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment="particulier",
                product_naam="",
                qty=qty,
                source="madeflow",
            )
            for d in dates
        )

    def _forecast(self, day: date) -> DailyForecast:
        return DailyForecast.objects.get(tenant=self.tenant, date=day, segment="particulier")

    def test_uitschieter_dag_telt_niet_mee_in_de_fit(self) -> None:
        # Alleen zaterdagen open; drie op 40, één eenmalige piek op 400.
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        normaal = [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17)]
        outlier = date(2026, 1, 24)
        self._demand(normaal, 40)
        self._demand([outlier], 400)

        build_baseline(self.tenant, [date(2026, 4, 4)])  # toekomstige zaterdag
        met_piek = self._forecast(date(2026, 4, 4)).predicted_qty

        set_day_anomaly(tenant=self.tenant, day=outlier, is_anomalie=True, actor=self.user)
        build_baseline(self.tenant, [date(2026, 4, 4)])
        zonder_piek = self._forecast(date(2026, 4, 4)).predicted_qty

        self.assertLess(zonder_piek, met_piek)
