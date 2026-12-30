"""Tests voor de ``set_device_terminal``-view (mollie-pinterminal COMMIT_6).

Geldige keuze opgeslagen + ``log_activity``, terminal van een andere tenant →
400, geen rol → 403, anoniem → 302, geen vertrouwd toestel → 400, en wissen via
``null``. De serializer-buitendeur zelf zit in ``tests_serializers_device_terminal``.
De device-cookie wordt net als in productie gehasht (``hash_device_token``).
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from orders.models.location import PickupLocation
from payments.models import MollieTerminal


@override_settings(ALLOWED_HOSTS=["*"])
class SetDeviceTerminalViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_1"
        )
        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.raw_token = "device-token-abc"  # noqa: S105
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            device_token_hash=hash_device_token(self.raw_token),
            label="Balie-tablet",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")
        self.client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token

    def _post(self, terminal: object, *, client: Client | None = None) -> Any:
        return (client or self.client).post(
            "/api/pin/terminal/set/",
            data=json.dumps({"terminal": terminal}),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_kiest_terminal_slaat_op_en_logt(self) -> None:
        resp = self._post(self.terminal.pk)
        self.assertEqual(resp.status_code, 200)
        self.device.refresh_from_db()
        self.assertEqual(self.device.selected_terminal, self.terminal)
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassa_terminal_gekozen").exists()
        )

    def test_null_wist_de_keuze(self) -> None:
        self.device.selected_terminal = self.terminal
        self.device.save(update_fields=["selected_terminal"])
        resp = self._post(None)
        self.assertEqual(resp.status_code, 200)
        self.device.refresh_from_db()
        self.assertIsNone(self.device.selected_terminal)

    def test_andere_tenant_terminal_geeft_400(self) -> None:
        other_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        ander = MollieTerminal.objects.create(
            tenant=self.other_tenant, location=other_location, mollie_terminal_id="term_ander"
        )
        resp = self._post(ander.pk)
        self.assertEqual(resp.status_code, 400)
        self.device.refresh_from_db()
        self.assertIsNone(self.device.selected_terminal)

    def test_geen_vertrouwd_toestel_geeft_400(self) -> None:
        self.client.cookies.pop(DEVICE_TOKEN_COOKIE, None)
        resp = self._post(self.terminal.pk)
        self.assertEqual(resp.status_code, 400)

    def test_geen_cashier_rol_geeft_403(self) -> None:
        User.objects.create_user(username="geenrol", password="pw")  # noqa: S106
        client = Client()
        client.login(username="geenrol", password="pw")
        client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token
        resp = self._post(self.terminal.pk, client=client)
        self.assertEqual(resp.status_code, 403)

    def test_anoniem_wordt_omgeleid(self) -> None:
        resp = self._post(self.terminal.pk, client=Client())
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])
