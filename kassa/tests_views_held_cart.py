"""HTTP-tests voor de held-cart-endpoints (opslaan/lijst/weggooien/terugladen).

Cashier-gated en tenant-gescoopt via host-routing. Dekt happy paths, niet-cashier
-> 403, lege body -> 400 en cross-tenant -> 404 (geen effect).
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import HeldCart
from kassa.services.held_cart import save_held_cart

_LINES: list[dict[str, Any]] = [
    {"productId": 1, "productName": "Volkoren", "qty": 2, "unitPrice": 3.5}
]


@override_settings(ALLOWED_HOSTS=["*"])
class HeldCartViewTests(MadeFlowTestCase):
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

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        return self.cashier_client.post(
            path,
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def _seed(self, tenant: Tenant, label: str = "Tafel 3") -> HeldCart:
        return save_held_cart(tenant=tenant, cashier=self.cashier, label=label, lines=_LINES)

    # --- save ---

    def test_save_maakt_kladje(self) -> None:
        resp = self._post("/api/held-cart/save/", {"label": "Tafel 3", "lines": _LINES})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["label"], "Tafel 3")
        self.assertTrue(HeldCart.objects.filter(pk=body["id"], tenant=self.tenant).exists())

    def test_save_lege_body_400(self) -> None:
        resp = self._post("/api/held-cart/save/", {})
        self.assertEqual(resp.status_code, 400)

    def test_save_lege_lines_400(self) -> None:
        resp = self._post("/api/held-cart/save/", {"label": "Tafel 3", "lines": []})
        self.assertEqual(resp.status_code, 400)

    def test_save_niet_cashier_403(self) -> None:
        User.objects.create_user(username="norole", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole", password="pw")
        resp = client.post(
            "/api/held-cart/save/",
            data=json.dumps({"label": "Tafel 3", "lines": _LINES}),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)

    # --- list ---

    def test_list_toont_open_kladjes(self) -> None:
        kladje = self._seed(self.tenant)

        resp = self.cashier_client.get("/api/held-cart/list/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        carts = resp.json()["carts"]
        self.assertEqual(len(carts), 1)
        self.assertEqual(carts[0]["id"], kladje.pk)
        self.assertEqual(carts[0]["line_count"], 1)
        self.assertNotIn("total", carts[0])

    # --- discard ---

    def test_discard_verwijdert(self) -> None:
        kladje = self._seed(self.tenant)

        resp = self._post("/api/held-cart/discard/", {"held_cart_id": kladje.pk})

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertFalse(HeldCart.objects.filter(pk=kladje.pk).exists())

    def test_discard_onbekend_id_404(self) -> None:
        resp = self._post("/api/held-cart/discard/", {"held_cart_id": 999999})
        self.assertEqual(resp.status_code, 404)

    def test_discard_cross_tenant_404(self) -> None:
        ander = Tenant.objects.create(name="Andere", slug="andere", domain="ander.nl")
        vreemd = self._seed(ander, label="Vreemd")

        resp = self._post("/api/held-cart/discard/", {"held_cart_id": vreemd.pk})

        self.assertEqual(resp.status_code, 404)
        self.assertTrue(HeldCart.objects.filter(pk=vreemd.pk).exists())

    # --- resume ---

    def test_resume_geeft_lines_en_verwijdert(self) -> None:
        kladje = self._seed(self.tenant)

        resp = self._post("/api/held-cart/resume/", {"held_cart_id": kladje.pk})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["lines"], _LINES)
        self.assertEqual(body["label"], "Tafel 3")
        self.assertFalse(HeldCart.objects.filter(pk=kladje.pk).exists())

    def test_resume_cross_tenant_404(self) -> None:
        ander = Tenant.objects.create(name="Andere", slug="andere", domain="ander.nl")
        vreemd = self._seed(ander, label="Vreemd")

        resp = self._post("/api/held-cart/resume/", {"held_cart_id": vreemd.pk})

        self.assertEqual(resp.status_code, 404)
        self.assertTrue(HeldCart.objects.filter(pk=vreemd.pk).exists())
