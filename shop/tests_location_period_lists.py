"""Kiesbare locatielijsten laten een locatie met een verlopen periode weg."""

from __future__ import annotations

from datetime import date, datetime

from django.test import override_settings
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from orders.views.order_create import _build_context
from shop.services.homepage_service import build_shop_home_context

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class LocationPeriodListsTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 9, 20, 9, 0, 0)  # zondag, dag na de markt

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.komend = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt oktober", available_from=date(2026, 10, 3)
        )
        self.voorbij = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt september",
            available_from=date(2026, 9, 19),
            available_until=date(2026, 9, 19),
        )

    def test_webshop_locatie_api(self) -> None:
        resp = APIClient().get("/api/pickup-locations/", HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        names = {row["name"] for row in rows}
        self.assertEqual(names, {"Winkel", "Markt oktober"})

    def test_homepage_context(self) -> None:
        names = {loc.name for loc in build_shop_home_context(self.tenant)["pickup_locations"]}
        self.assertEqual(names, {"Winkel", "Markt oktober"})

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_bestel_landing(self) -> None:
        resp = self.client.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        names = {loc.name for loc in resp.context["pickup_locations"]}
        self.assertEqual(names, {"Winkel", "Markt oktober"})

    def test_backoffice_nieuwe_order(self) -> None:
        names = {row["name"] for row in _build_context(self.tenant)["pickup_locations_data"]}
        self.assertEqual(names, {"Winkel", "Markt oktober"})
