from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from forecasting.models import DailyForecast

URL = "/api/forecasting/forecasts/"


def _forecast(tenant: Tenant, day: date, segment: str = "particulier") -> DailyForecast:
    return DailyForecast.objects.create(
        tenant=tenant,
        date=day,
        segment=segment,
        predicted_qty=42.0,
        predicted_low=30.0,
        predicted_high=55.0,
        confidence=0.8,
        model_version="baseline-v1",
    )


class ForecastApiTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.forecasting_enabled = True
        self.tenant.save(update_fields=["forecasting_enabled"])

    def test_ingelogde_bakker_ziet_forecasts(self) -> None:
        _forecast(self.tenant, date(2026, 4, 4))
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()), 1)

    def test_anon_krijgt_geen_toegang(self) -> None:
        # Session-auth zonder WWW-Authenticate -> DRF geeft 403 (niet 401) voor anon.
        anon = Client()
        self.assertEqual(anon.get(URL).status_code, 403)

    def test_niet_staff_krijgt_403(self) -> None:
        User = get_user_model()
        User.objects.create_user(username="buitenstaander", password="pw12345")
        buiten = Client()
        buiten.login(username="buitenstaander", password="pw12345")
        self.assertEqual(buiten.get(URL).status_code, 403)

    def test_flag_uit_krijgt_403(self) -> None:
        self.tenant.forecasting_enabled = False
        self.tenant.save(update_fields=["forecasting_enabled"])
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_tenant_isolatie(self) -> None:
        _forecast(self.tenant, date(2026, 4, 4))
        _forecast(self.other_tenant, date(2026, 4, 4))
        resp = self.client.get(URL)
        self.assertEqual(len(resp.json()), 1)  # alleen de eigen tenant

    def test_datum_filter(self) -> None:
        _forecast(self.tenant, date(2026, 4, 1))
        _forecast(self.tenant, date(2026, 4, 10))
        resp = self.client.get(URL, {"date_from": "2026-04-05", "date_to": "2026-04-15"})
        self.assertEqual(resp.status_code, 200)
        dagen = [rij["date"] for rij in resp.json()]
        self.assertEqual(dagen, ["2026-04-10"])

    def test_ongeldige_datum_geeft_400(self) -> None:
        resp = self.client.get(URL, {"date_from": "geen-datum"})
        self.assertEqual(resp.status_code, 400)
