"""Webshop-datums kennen de extra open dag van een afhaallocatie."""

from __future__ import annotations

from datetime import date, datetime

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.response import Response
from rest_framework.test import APIClient

from announcements.models import Announcement
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import PickupLocation

WOENSDAG = date(2026, 12, 23)
EXTRA = {"2026-12-23": {"from": "08:00", "until": "13:00"}}
EXTRA_ITEM = {"date": "2026-12-23", "from": "08:00", "until": "13:00"}


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class WebshopDatesExtraDayTests(FrozenTimeMixin, TwoTenantTestCase):
    """available-dates en checkout-config met een extra open dag."""

    FIXED_NOW = datetime(2026, 12, 14, 9, 0, 0)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Voorbeeld",
            open_days=[4, 5, 6, 7],
            extra_open_days=EXTRA,
        )
        self.other_winkel = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere bakkerij", open_days=[4, 5, 6, 7]
        )
        self.api = APIClient()

    def _dates(self, host: str | None = None, **params: str) -> Response:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=host or self.TENANT_DOMAIN)

    def test_met_locatie_staat_de_extra_dag_in_beide_velden(self) -> None:
        resp = self._dates(location=str(self.winkel.pk), with_closed="1")

        self.assertEqual(resp.status_code, 200)
        self.assertIn("2026-12-23", [d["date"] for d in resp.data["available_dates"]])
        self.assertEqual(resp.data["extra_open_dates"], [EXTRA_ITEM])

    def test_het_datum_item_draagt_de_tijden_alleen_op_de_extra_dag(self) -> None:
        resp = self._dates(location=str(self.winkel.pk), with_closed="1")

        items = {d["date"]: d for d in resp.data["available_dates"]}
        self.assertEqual(items["2026-12-23"]["extra_open"], {"from": "08:00", "until": "13:00"})
        self.assertNotIn("extra_open", items["2026-12-24"])

    def test_alle_locaties_toont_de_extra_dag_van_een_locatie(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Afhaalpunt", open_days=[5])

        resp = self._dates(with_closed="1")

        available = [d["date"] for d in resp.data["available_dates"]]
        self.assertIn("2026-12-23", available)
        self.assertEqual(available, sorted(available))
        self.assertNotIn("2026-12-16", available)  # gewone dichte woensdag
        self.assertEqual(resp.data["extra_open_dates"], [EXTRA_ITEM])

    def test_platte_lijst_bevat_de_extra_dag(self) -> None:
        resp = self._dates(location=str(self.winkel.pk))

        self.assertIn("2026-12-23", [d["date"] for d in resp.data])

    def test_sluiting_op_de_extra_dag_wint(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Dicht",
            start_date=WOENSDAG,
            end_date=WOENSDAG,
            blocks_orders=True,
        )

        for params in ({"location": str(self.winkel.pk)}, {}):
            with self.subTest(params=params):
                resp = self._dates(with_closed="1", **params)
                self.assertNotIn("2026-12-23", [d["date"] for d in resp.data["available_dates"]])
                self.assertEqual(resp.data["extra_open_dates"], [])

    def test_locatie_zonder_extra_dag_geeft_lege_lijst(self) -> None:
        punt = PickupLocation.objects.create(tenant=self.tenant, name="Afhaalpunt", open_days=[5])

        resp = self._dates(location=str(punt.pk), with_closed="1")

        self.assertEqual(resp.data["extra_open_dates"], [])
        self.assertNotIn("2026-12-23", [d["date"] for d in resp.data["available_dates"]])

    def test_andere_tenant_ziet_de_extra_dag_niet(self) -> None:
        eigen = self._dates(host=self.OTHER_DOMAIN, with_closed="1")
        self.assertEqual(eigen.data["extra_open_dates"], [])
        self.assertNotIn("2026-12-23", [d["date"] for d in eigen.data["available_dates"]])

        # De locatie van tenant A opvragen via tenant B geeft de extra dag niet prijs.
        gekruist = self._dates(
            host=self.OTHER_DOMAIN, location=str(self.winkel.pk), with_closed="1"
        )
        self.assertEqual(gekruist.data["extra_open_dates"], [])

    def test_inactieve_locatie_levert_geen_extra_dag_in_de_unie(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Afhaalpunt", open_days=[5])
        self.winkel.is_active = False
        self.winkel.save(update_fields=["is_active"])

        resp = self._dates(with_closed="1")

        self.assertEqual(resp.data["extra_open_dates"], [])

    def test_checkout_config_geeft_extra_open_dates(self) -> None:
        resp = self.api.get(
            "/api/checkout-config/",
            {"location": str(self.winkel.pk)},
            HTTP_HOST=self.TENANT_DOMAIN,
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["extra_open_dates"], [EXTRA_ITEM])
        self.assertIn("2026-12-23", [d["date"] for d in resp.data["available_dates"]])

    def test_extra_dag_kost_geen_extra_queries(self) -> None:
        def count(**params: str) -> int:
            with CaptureQueriesContext(connection) as ctx:
                self._dates(with_closed="1", **params)
            return len(ctx)

        count()  # opwarmen: de eerste aanvraag vult caches (tenant-routing)
        met_locatie, met_unie = count(location=str(self.winkel.pk)), count()
        self.winkel.extra_open_days = {}
        self.winkel.save(update_fields=["extra_open_days"])

        self.assertEqual(count(location=str(self.winkel.pk)), met_locatie)
        self.assertEqual(count(), met_unie)
