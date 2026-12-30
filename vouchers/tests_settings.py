"""Settings-tab "Cadeaubonnen": alleen de eigenaar, alleen eigen bonnen (backoffice op localhost)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from vouchers.models import GiftVoucher
from vouchers.services.codes import find_voucher
from vouchers.tests_hulp import maak_bon, zet_bonnen_aan


class CadeaubonnenTabTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "cadeaubonnen"})

    def post(self, client: Client | None = None, **data: Any) -> Any:
        return (client or self.client).post(self.url, data, follow=True)

    def test_tab_staat_in_het_menu_en_toont_de_lege_staat(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/settings/cadeaubonnen/"')
        self.assertContains(response, "Nog geen cadeaubonnen verkocht.")
        self.assertNotContains(response, "Bon overnemen")

    def test_eigenaar_zet_cadeaubonnen_aan_met_een_geldigheid(self) -> None:
        response = self.post(action="settings", enabled="on", valid_months="36")
        self.assertContains(response, "Cadeaubonnen staan aan.")
        self.tenant.refresh_from_db()
        self.assertEqual(
            (self.tenant.gift_vouchers_enabled, self.tenant.gift_voucher_valid_months), (True, 36)
        )
        self.assertContains(response, "Bon overnemen")

    def test_te_korte_geldigheid_wordt_geweigerd_met_een_zin(self) -> None:
        response = self.post(action="settings", enabled="on", valid_months="12")
        self.assertContains(response, "minimaal 24 maanden")
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.gift_vouchers_enabled)

    def test_lijst_toont_alleen_de_laatste_vier_tekens_en_alleen_eigen_bonnen(self) -> None:
        zet_bonnen_aan(self.tenant)
        maak_bon(self.tenant, "7K2M-9XQP-4HTD", "25.00")
        maak_bon(self.other_tenant, "R3WN-6GJC-8VYA", "10.00")
        response = self.client.get(self.url)
        self.assertContains(response, "...4HTD")
        self.assertNotContains(response, "7K2M")
        self.assertNotContains(response, "8VYA")
        self.assertContains(response, "Op alle bonnen samen staat € 25,00.")
        self.assertContains(response, "Nu te besteden: € 25,00 op 1 bonnen")

    def test_blokkeren_en_deblokkeren(self) -> None:
        zet_bonnen_aan(self.tenant)
        bon = maak_bon(self.tenant, "7K2M-9XQP-4HTD", "25.00")
        self.assertContains(self.post(action="block", item_id=bon.pk), "is geblokkeerd")
        bon.refresh_from_db()
        self.assertIsNotNone(bon.blocked_at)
        self.post(action="unblock", item_id=bon.pk)
        bon.refresh_from_db()
        self.assertIsNone(bon.blocked_at)

    def test_bon_van_een_andere_bakkerij_blokkeren_kan_niet(self) -> None:
        vreemd = maak_bon(self.other_tenant, "R3WN-6GJC-8VYA", "10.00")
        self.assertContains(
            self.post(action="block", item_id=vreemd.pk), "Cadeaubon niet gevonden."
        )
        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.blocked_at)

    def test_overnemen_toont_de_nieuwe_code_een_keer(self) -> None:
        zet_bonnen_aan(self.tenant)
        response = self.post(action="import", amount="50,00", valid_until="")
        bon = GiftVoucher.objects.for_tenant(self.tenant).get()
        self.assertContains(response, bon.code)
        self.assertEqual(find_voucher(self.tenant, bon.code), bon)
        self.assertNotContains(self.client.get(self.url), bon.code)

    def test_medewerker_zonder_eigenaarsrol_komt_er_niet_in(self) -> None:
        zet_bonnen_aan(self.tenant)
        medewerker = User.objects.create_user(username="mw", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        client = Client()
        client.login(username="mw", password="pw")
        response = client.post(self.url, {"action": "import", "amount": "50"})
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())

    def test_bonmail_opnieuw_sturen_alleen_bij_een_bon_met_een_bestelling(self) -> None:
        zet_bonnen_aan(self.tenant)
        los = maak_bon(self.tenant, "7K2M-9XQP-4HTD", "25.00")
        response = self.post(action="mail", item_id=los.pk)
        self.assertContains(response, "Bij deze bon hoort geen bestelling")
        self.assertNotContains(self.client.get(self.url), "Bonmail opnieuw sturen")


class EnkelvoudigVinkjeTests(TwoTenantTestCase):
    """Koude blik trein: zonder boeking blokkeerde het vinkje elke verkoop uit die categorie."""

    def setUp(self) -> None:
        super().setUp()
        from products.models import ProductCategory

        self.url = reverse("core:settings_tab", kwargs={"tab": "cadeaubonnen"})
        zet_bonnen_aan(self.tenant)
        self.ijs = ProductCategory.objects.create(tenant=self.tenant, name="IJsbonnen")

    def test_zonder_boeking_geen_vinkje_en_opslaan_raakt_het_niet(self) -> None:
        with patch("vouchers.services.single_purpose.BOOKING_READY", False):
            response = self.client.get(self.url)
            self.assertNotContains(response, "Bonnen voor één btw-tarief")
            self.client.post(
                self.url,
                {"action": "settings", "enabled": "on", "single_purpose": [self.ijs.pk]},
            )
        self.ijs.refresh_from_db()
        self.assertFalse(self.ijs.single_purpose_voucher)

    def test_met_boeking_staat_het_vinkje_er(self) -> None:
        with patch("vouchers.services.single_purpose.BOOKING_READY", True):
            response = self.client.get(self.url)
            self.assertContains(response, "Bonnen voor één btw-tarief")
            self.client.post(
                self.url,
                {"action": "settings", "enabled": "on", "single_purpose": [self.ijs.pk]},
            )
        self.ijs.refresh_from_db()
        self.assertTrue(self.ijs.single_purpose_voucher)
