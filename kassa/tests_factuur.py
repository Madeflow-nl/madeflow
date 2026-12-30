"""Tests voor "Factuur sturen" in de kassa-Geschiedenis: serializer en view."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client, RequestFactory, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from kassa.serializers_factuur import FactuurSturenSerializer
from kassa.tests_services_factuur import LINK, SEND, KassaFactuurBase
from orders.models import Order


class FactuurSturenSerializerTests(KassaFactuurBase):
    def _valid(self, data: dict[str, Any]) -> FactuurSturenSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        s = FactuurSturenSerializer(data=data, context={"request": request})
        s.is_valid()
        return s

    def test_nieuwe_factuur_vraagt_email(self) -> None:
        order = self._order()
        s = self._valid({"order_id": order.pk, "naam": "X"})
        self.assertIn("email", s.errors)

    def test_compleet_is_geldig(self) -> None:
        order = self._order()
        s = self._valid({"order_id": order.pk, "naam": "X", "email": "x@example.com"})
        self.assertEqual(s.errors, {})

    def test_andere_tenant_ongeldig(self) -> None:
        vreemd = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        s = self._valid({"order_id": vreemd.pk, "naam": "X", "email": "x@example.com"})
        self.assertIn("order_id", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
@patch(LINK)
@patch(SEND, return_value=True)
class FactuurViewTests(KassaFactuurBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassafactuur", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.kassa = Client()
        self.kassa.login(username="kassafactuur", password="pw")

    def _post(self, client: Client, data: dict[str, Any]) -> Any:
        return client.post(
            "/api/factuur/",
            data=json.dumps(data),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_cashier_stuurt_factuur(self, mock_send: MagicMock, mock_link: MagicMock) -> None:
        order = self._order()
        resp = self._post(self.kassa, {"order_id": order.pk, "naam": "S", "email": "s@example.com"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["is_paid"])
        self.assertTrue(body["verstuurd"])
        self.assertTrue(body["invoice_number"])

    def test_info_endpoint(self, mock_send: MagicMock, mock_link: MagicMock) -> None:
        order = self._order()
        resp = self.kassa.get(f"/api/factuur/{order.pk}/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["order_id"], order.pk)

    def test_zonder_rol_geweigerd(self, mock_send: MagicMock, mock_link: MagicMock) -> None:
        User.objects.create_user(username="zonderrol", password="pw")  # noqa: S106
        client = Client()
        client.login(username="zonderrol", password="pw")
        order = self._order()
        resp = self._post(client, {"order_id": order.pk, "naam": "S", "email": "s@example.com"})
        self.assertEqual(resp.status_code, 403)
        mock_send.assert_not_called()
