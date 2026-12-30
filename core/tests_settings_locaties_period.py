"""Instellingen > Afhaallocaties: beschikbaarheidsperiode opslaan, tonen en weigeren."""

from __future__ import annotations

from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from recurring_orders.tests_closure_skip import (
    _make_product,
    _make_schedule,
    _make_template_order,
)


class SettingsLocatiesPeriodTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 9, 14, 9, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        owner = get_user_model().objects.create_user(username="periode-owner", password="x")
        TenantStaff.objects.create(user=owner, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(owner)
        self.url = reverse("core:settings_tab", kwargs={"tab": "locaties"})

    def test_create_slaat_periode_op_en_tab_toont_hem(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Conferentie",
                "type": "market",
                "available_from": "2026-09-19",
                "available_until": "2026-09-19",
                "is_active": "on",
            },
        )

        location = PickupLocation.objects.get(tenant=self.tenant, name="Conferentie")
        self.assertEqual(location.available_from, date(2026, 9, 19))
        self.assertEqual(location.available_until, date(2026, 9, 19))
        page = self.client.get(self.url).content.decode()
        self.assertIn("Tijdelijk: 19-09-2026 t/m 19-09-2026", page)
        self.assertIn('value="2026-09-19"', page)

    def test_update_kan_periode_weer_leegmaken(self) -> None:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", type="market", available_until=date(2026, 9, 19)
        )

        self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(location.pk),
                "name": "Markt",
                "type": "market",
                "available_from": "",
                "available_until": "",
                "is_active": "on",
            },
        )

        location.refresh_from_db()
        self.assertFalse(location.is_temporary)

    def test_update_weigert_periode_op_locatie_met_vaste_bestelling(self) -> None:
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", type="shop")
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        template = _make_template_order(self.tenant, self.customer, product, location)
        _make_schedule(self.tenant, self.customer, template, next_run=date(2026, 9, 21))

        response = self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(location.pk),
                "name": "Winkel",
                "type": "shop",
                "available_until": "2026-09-30",
                "is_active": "on",
            },
            follow=True,
        )

        location.refresh_from_db()
        self.assertIsNone(location.available_until)
        self.assertContains(response, "1 lopende vaste bestelling(en)")

    def test_verlopen_badge(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant, name="Oude markt", available_until=date(2026, 9, 1)
        )
        self.assertContains(self.client.get(self.url), "Verlopen")
