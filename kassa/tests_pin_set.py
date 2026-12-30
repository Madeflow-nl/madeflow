"""Integratietests voor het pincode-instellen-scherm (HTTP-laag).

PLAN_KASSA_PINCODE_LOGIN COMMIT_6b. De form/service-logica (PinSetForm + set_pin
+ pin_collision) is in tests_forms_pin.py / tests_services_pin.py gedekt; hier het
end-to-end HTTP-gedrag van de view: tonen (GET), opslaan + botsing (POST), gating.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.pin_auth import PIN_SET_STAFF_THRESHOLD, PIN_SET_TENANT_THRESHOLD, set_pin


@override_settings(ALLOWED_HOSTS=["*"])
class PinSetViewTests(MadeFlowTestCase):
    """/pin/set/ toont het scherm (GET) en zet de pincode (POST)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass"  # noqa: S106
        )
        self.cashier = TenantStaff.objects.create(
            user=self.cashier_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")

    def _post(self, pin: str, herhaling: str) -> Any:
        return self.client.post(
            "/pin/set/",
            {"pin": pin, "pin_herhaling": herhaling},
            HTTP_HOST=self.kassa_host,
        )

    def test_get_toont_instelscherm(self) -> None:
        resp = self.client.get("/pin/set/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/pin_set.html", [t.name for t in resp.templates])
        self.assertIn("Stel je pincode in", resp.content.decode())

    def test_geldige_pin_wordt_opgeslagen_en_redirect(self) -> None:
        resp = self._post("123456", "123456")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/")
        self.cashier.refresh_from_db()
        self.assertTrue(check_password("123456", self.cashier.pin_hash))
        self.assertEqual(self.cashier.login_type, "pin")

    def test_botsing_herrendert_met_melding(self) -> None:
        collega_user = User.objects.create_user(username="collega", password="pw")
        collega = TenantStaff.objects.create(
            user=collega_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        set_pin(collega, "246810")
        resp = self._post("246810", "246810")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("al in gebruik", resp.content.decode())
        self.cashier.refresh_from_db()
        self.assertEqual(self.cashier.pin_hash, "")

    def test_herhaling_mismatch_herrendert(self) -> None:
        resp = self._post("123456", "654321")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("niet gelijk", resp.content.decode())
        self.cashier.refresh_from_db()
        self.assertEqual(self.cashier.pin_hash, "")

    def test_anoniem_wordt_geweerd(self) -> None:
        resp = Client().get("/pin/set/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)


@override_settings(ALLOWED_HOSTS=["*"])
class PinSetRemTests(MadeFlowTestCase):
    """Elke kandidaat op /pin/set/ telt: geen botsingsorakel om pincodes af te grazen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")
        collega_user = User.objects.create_user(username="eigenaar", password="pw")
        collega = TenantStaff.objects.create(
            user=collega_user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        set_pin(collega, "246810")

    def test_rem_per_medewerker_verbergt_botsing_ook_in_nieuwe_sessie(self) -> None:
        for _ in range(PIN_SET_STAFF_THRESHOLD):
            self.client.post(
                "/pin/set/", {"pin": "111111", "pin_herhaling": "222222"}, HTTP_HOST=self.kassa_host
            )
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")
        resp = self.client.post(
            "/pin/set/", {"pin": "246810", "pin_herhaling": "246810"}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn("al in gebruik", resp.content.decode())
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassa_pin_set_limited").exists()
        )

    def test_rem_per_bakkerij_over_medewerkers_heen(self) -> None:
        for i in range(PIN_SET_TENANT_THRESHOLD):
            user = User.objects.create_user(username=f"kassa{i}", password="pw")
            TenantStaff.objects.create(user=user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
            client = Client()
            client.force_login(user)
            client.post(
                "/pin/set/", {"pin": "111111", "pin_herhaling": "222222"}, HTTP_HOST=self.kassa_host
            )
        resp = self.client.post(
            "/pin/set/", {"pin": "246810", "pin_herhaling": "246810"}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn("al in gebruik", resp.content.decode())
