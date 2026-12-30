"""Integratietests voor de kassa Profiel-pagina (HTTP-laag, COMMIT_4).

De form/service-logica (VoornaamForm + set_voornaam + uniek-per-tenant) is in
accounts/tests_forms.py + accounts/tests_services_profiel.py gedekt; hier het
end-to-end HTTP-gedrag van de view: tonen (GET), opslaan + dubbel (POST), gating
(anoniem) en host-tenant-isolatie.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class ProfielViewTests(MadeFlowTestCase):
    """/profiel/ toont (GET) + zet de voornaam (POST) voor de ingelogde staf."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass", first_name="Sanne"  # noqa: S106
        )
        self.cashier = TenantStaff.objects.create(
            user=self.cashier_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")

    def _post(self, first_name: str) -> Any:
        return self.client.post("/profiel/", {"first_name": first_name}, HTTP_HOST=self.kassa_host)

    def test_get_toont_profiel_met_huidige_voornaam(self) -> None:
        resp = self.client.get("/profiel/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/profiel.html", [t.name for t in resp.templates])
        self.assertIn("Sanne", resp.content.decode())

    def test_geldige_voornaam_wordt_opgeslagen_en_redirect(self) -> None:
        resp = self._post("Bram")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/profiel/")
        self.cashier_user.refresh_from_db()
        self.assertEqual(self.cashier_user.first_name, "Bram")

    def test_dubbel_in_tenant_herrendert_zonder_save(self) -> None:
        collega = User.objects.create_user(
            username="collega", password="pw", first_name="Bram"  # noqa: S106
        )
        TenantStaff.objects.create(user=collega, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        resp = self._post("bram")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("al in gebruik", resp.content.decode())
        self.cashier_user.refresh_from_db()
        self.assertEqual(self.cashier_user.first_name, "Sanne")

    def test_leeg_herrendert_zonder_save(self) -> None:
        resp = self._post("   ")
        self.assertEqual(resp.status_code, 200)
        self.cashier_user.refresh_from_db()
        self.assertEqual(self.cashier_user.first_name, "Sanne")

    def test_anoniem_wordt_naar_login_gestuurd(self) -> None:
        resp = Client().get("/profiel/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_staf_van_andere_tenant_krijgt_403(self) -> None:
        # Cashier van tenant A op de kassa-host van tenant B -> daar geen staf -> 403.
        Tenant.objects.create(
            name="Andere Bakkerij",
            slug="ander",
            domain="anderbakkerij.nl",
            domain_verified=True,
        )
        TenantRoutingMiddleware.invalidate_cache()
        resp = self.client.get("/profiel/", HTTP_HOST="kassa.anderbakkerij.nl")
        self.assertEqual(resp.status_code, 403)
