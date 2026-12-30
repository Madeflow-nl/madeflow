"""Superuser die op een demo-bakkerij meekijkt: inloggen mag, 2FA volgt, schrijven blijft dicht.

De productowner 5 dec 2026 (keuze 1c): een eigen superuser op demo en test. Op een demo-tenant blokkeerde het
schrijfslot ook het inloggen zelf, en requires_totp vroeg daar nooit de tweede factor.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import Client, override_settings

from core.hostnames import tenant_routes
from core.middleware import TenantRoutingMiddleware
from core.models import Tenant
from core.test_base import MadeFlowTestCase


@override_settings(ALLOWED_HOSTS=["*"], TOTP_ENFORCEMENT_ENABLED=True)
class DemoSuperuserLoginTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.filter(pk=self.tenant.pk).update(is_demo=True)
        self.admin = get_user_model().objects.create_user(
            username="meekijker", password="Lang-en-sterk-123!", is_superuser=True, is_staff=True
        )
        TenantRoutingMiddleware.invalidate_cache()
        tenant = Tenant.objects.get(pk=self.tenant.pk)
        host = next(h for h, conf in tenant_routes(tenant) if conf == "bakery_backoffice.urls")
        self.anoniem = Client(HTTP_HOST=host)

    def test_inloggen_gaat_door_en_vraagt_de_tweede_factor(self) -> None:
        r = self.anoniem.post(
            "/login/", {"username": "meekijker", "password": "Lang-en-sterk-123!"}
        )
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("demo=1", r["Location"])
        self.assertEqual(int(self.anoniem.session["_auth_user_id"]), self.admin.pk)
        r = self.anoniem.get("/orders/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/account/2fa/", r["Location"])

    def test_schrijven_blijft_dicht_voor_de_superuser(self) -> None:
        self.anoniem.force_login(self.admin)
        r = self.anoniem.post("/api/la-open/", {}, HTTP_ACCEPT="application/json")
        self.assertNotIn(r.status_code, (200, 201, 204))
