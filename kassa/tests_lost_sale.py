"""HTTP-tests voor de uitverkocht-tik-endpoints (LostSale).

Cashier-gated en tenant-gescoopt via host-routing. Service-tests staan in
`kassa/tests_services.py`.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import LostSale


@override_settings(ALLOWED_HOSTS=["*"])
class LostSaleViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

    def _post(self, path: str) -> Any:
        return self.cashier_client.post(path, HTTP_HOST=self.kassa_host)

    def test_tik_hoogt_teller_op(self) -> None:
        r1 = self._post("/api/lost-sale/")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["count"], 1)
        self.assertEqual(self._post("/api/lost-sale/").json()["count"], 2)

    def test_undo_verlaagt(self) -> None:
        self._post("/api/lost-sale/")
        self._post("/api/lost-sale/")
        self.assertEqual(self._post("/api/lost-sale/undo/").json()["count"], 1)

    def test_niet_cashier_krijgt_403(self) -> None:
        User.objects.create_user(username="buiten", password="pw")  # noqa: S106
        buiten = Client()
        buiten.login(username="buiten", password="pw")
        resp = buiten.post("/api/lost-sale/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(LostSale.objects.filter(tenant=self.tenant).exists())

    def test_get_niet_toegestaan(self) -> None:
        resp = self.cashier_client.get("/api/lost-sale/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 405)
