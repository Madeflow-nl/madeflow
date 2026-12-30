"""Webshop-datums volgen de beschikbaarheidsperiode van een afhaallocatie."""

from __future__ import annotations

from datetime import date, datetime

from django.test import override_settings
from rest_framework.response import Response
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation

SHOP_DOMAIN = "testbakkerij.nl"
ZATERDAG = date(2026, 9, 19)


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class WebshopDatesLocationPeriodTests(FrozenTimeMixin, MadeFlowTestCase):
    """available-dates en checkout-config met een tijdelijke locatie."""

    FIXED_NOW = datetime(2026, 9, 14, 9, 0, 0)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", open_days=[1, 2, 3, 4, 5]
        )
        self.markt = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            open_days=[6],
            available_from=ZATERDAG,
            available_until=ZATERDAG,
        )
        self.api = APIClient()

    def _dates(self, **params: str) -> Response:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=SHOP_DOMAIN)

    def test_tijdelijke_locatie_geeft_alleen_de_periode(self) -> None:
        resp = self._dates(location=str(self.markt.pk), with_closed="1")

        self.assertEqual(resp.status_code, 200)
        available = [d["date"] for d in resp.data["available_dates"]]
        self.assertEqual(available, [ZATERDAG.isoformat()])
        # Buiten de periode is geen sluiting: geen rode dagen.
        self.assertEqual(resp.data["closed_dates"], [])

    def test_alle_locaties_toont_zaterdag_alleen_binnen_periode(self) -> None:
        resp = self._dates()

        saturdays = [d["date"] for d in resp.data if d["day"] == "Saturday"]
        self.assertEqual(saturdays, [ZATERDAG.isoformat()])
        self.assertIn("2026-09-21", [d["date"] for d in resp.data])  # maandag winkel

    def test_verlopen_locatie_geeft_geen_datums(self) -> None:
        self.markt.available_from = date(2026, 9, 5)
        self.markt.available_until = date(2026, 9, 12)
        self.markt.save(update_fields=["available_from", "available_until"])

        resp = self._dates(location=str(self.markt.pk))

        self.assertEqual(resp.data, [])

    def test_checkout_config_volgt_de_periode(self) -> None:
        resp = self.api.get(
            "/api/checkout-config/", {"location": str(self.markt.pk)}, HTTP_HOST=SHOP_DOMAIN
        )

        self.assertEqual(resp.status_code, 200)
        available = [d["date"] for d in resp.data["available_dates"]]
        self.assertEqual(available, [ZATERDAG.isoformat()])
        self.assertEqual(resp.data["closed_dates"], [])
