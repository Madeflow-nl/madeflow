"""Tests voor de kassa-pin-flow views (mollie-pinterminal COMMIT_8).

``pin_start`` (bouwt order + activeert terminal), ``pin_status`` (poll),
``pin_cancel`` (stopt terminal + annuleert). Dekt de gating (403/302), de
fail-closed-statussen (geen terminal -> 400, al betaald -> 409) en de
tenant-isolatie op de order-ref-endpoints. De service-laag zelf wordt getest in
``tests_services_pin_sale`` - de gedeelde fixtures/helpers komen daar vandaan. De
Mollie-client is gemockt (``payments.services.MollieClient``).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.tests_services_pin_sale import (
    _CLIENT,
    _MOLLIE_ID,
    _client_with_create,
    _PinFixtureMixin,
)
from orders.models import Order
from payments.models import Payment
from payments.services_terminal import POS_METHOD


@override_settings(ALLOWED_HOSTS=["*"])
class PinTerminalViewTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.raw_token = "device-token-abc"  # noqa: S105
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            device_token_hash=hash_device_token(self.raw_token),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")
        self.client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token

    def _payload(self) -> dict[str, object]:
        return {
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "idempotency_key": str(uuid4()),
        }

    def _post(self, path: str, body: dict[str, object], *, client: Client | None = None) -> Any:
        return (client or self.client).post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    @patch(_CLIENT)
    def test_pin_start_ok_logt_en_belt_mollie(self, mock_cls: MagicMock) -> None:
        client = _client_with_create(mock_cls)
        resp = self._post("/api/pin/start/", self._payload())
        self.assertEqual(resp.status_code, 200)
        order_id = resp.json()["order_id"]
        self.assertTrue(Order.objects.filter(pk=order_id).exclude(status="completed").exists())
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="kassa_pinbetaling_gestart"
            ).exists()
        )
        client.payments.create.assert_called_once()

    @patch(_CLIENT)
    def test_pin_start_zonder_gekozen_terminal_400(self, mock_cls: MagicMock) -> None:
        self.device.selected_terminal = None
        self.device.save(update_fields=["selected_terminal"])
        resp = self._post("/api/pin/start/", self._payload())
        self.assertEqual(resp.status_code, 400)
        mock_cls.assert_not_called()

    @patch(_CLIENT)
    def test_pin_start_terminal_nog_bezig_400_geen_502(self, mock_cls: MagicMock) -> None:
        """Staat er nog een 'open' pinopdracht op de terminal, dan een nette 400, geen 502."""
        # Andere order van deze tenant met een openstaande POS-betaling op dezelfde terminal.
        other = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        Payment.objects.create(
            order=other,
            amount=Decimal("5.00"),
            status="pending",
            method=POS_METHOD,
            mollie_payment_id="tr_open_view_1",
        )
        client = MagicMock()
        mollie_open = MagicMock()
        mollie_open.status = "open"
        mollie_open.details = {"terminalId": self.terminal.mollie_terminal_id}
        mollie_open.expires_at = "2099-01-01T00:00:00+00:00"  # nog geldig -> blokkeert
        client.payments.get.return_value = mollie_open
        mock_cls.return_value = client

        resp = self._post("/api/pin/start/", self._payload())

        self.assertEqual(resp.status_code, 400)
        self.assertIn("pinautomaat", resp.json()["detail"])
        client.payments.create.assert_not_called()

    def test_pin_start_zonder_cashier_rol_403(self) -> None:
        User.objects.create_user(username="geenrol", password="pw")  # noqa: S106
        client = Client()
        client.login(username="geenrol", password="pw")
        client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token
        resp = self._post("/api/pin/start/", self._payload(), client=client)
        self.assertEqual(resp.status_code, 403)

    def test_pin_start_anoniem_wordt_omgeleid(self) -> None:
        resp = self._post("/api/pin/start/", self._payload(), client=Client())
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    @patch(_CLIENT)
    def test_pin_status_geeft_waiting(self, mock_cls: MagicMock) -> None:
        _client_with_create(mock_cls)
        order_id = self._post("/api/pin/start/", self._payload()).json()["order_id"]
        resp = self.client.get(
            "/api/pin/status/", {"order_id": order_id}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["state"], "waiting")

    @patch(_CLIENT)
    def test_pin_status_ververst_open_pos_status_bij_mollie(self, mock_cls: MagicMock) -> None:
        client = _client_with_create(mock_cls)
        order_id = self._post("/api/pin/start/", self._payload()).json()["order_id"]
        mollie_payment = MagicMock()
        mollie_payment.id = _MOLLIE_ID
        mollie_payment.status = "failed"
        mollie_payment.method = POS_METHOD
        mollie_payment.paid_at = None
        client.payments.get.return_value = mollie_payment

        resp = self.client.get(
            "/api/pin/status/", {"order_id": order_id}, HTTP_HOST=self.kassa_host
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["state"], "failed")
        client.payments.get.assert_called_once_with(_MOLLIE_ID)
        self.assertEqual(Payment.objects.get(order_id=order_id, method=POS_METHOD).status, "failed")

    @patch(_CLIENT)
    def test_pin_cancel_stopt_terminal_en_annuleert(self, mock_cls: MagicMock) -> None:
        client = _client_with_create(mock_cls)
        order_id = self._post("/api/pin/start/", self._payload()).json()["order_id"]
        resp = self._post("/api/pin/cancel/", {"order_id": order_id})
        self.assertEqual(resp.status_code, 200)
        client.payments.delete.assert_called_once_with(_MOLLIE_ID)
        self.assertEqual(Order.objects.get(pk=order_id).status, "cancelled")

    @patch(_CLIENT)
    def test_pin_cancel_al_betaald_409(self, mock_cls: MagicMock) -> None:
        _client_with_create(mock_cls)
        order_id = self._post("/api/pin/start/", self._payload()).json()["order_id"]
        pay = Payment.objects.get(order_id=order_id, method=POS_METHOD)
        pay.status = "paid"
        pay.save(update_fields=["status", "updated_at"])
        resp = self._post("/api/pin/cancel/", {"order_id": order_id})
        self.assertEqual(resp.status_code, 409)

    def test_pin_status_order_andere_tenant_404(self) -> None:
        other = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        resp = self.client.get(
            "/api/pin/status/", {"order_id": other.pk}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 404)

    # ── Afhaal-order afrekenen op de terminal (pickup_pin_start) ──────────────

    def _pickup_order(self, *, total: str = "6.00", payment_method: str = "cod") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method=payment_method,
            total=Decimal(total),
        )

    @patch(_CLIENT)
    def test_pickup_pin_start_ok_zet_marker_en_pending_pos(self, mock_cls: MagicMock) -> None:
        client = _client_with_create(mock_cls)
        order = self._pickup_order(total="6.00")
        resp = self._post(
            "/api/pickup/pin/start/", {"order_id": order.pk, "idempotency_key": str(uuid4())}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["amount"], "6.00")
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        self.assertNotEqual(order.status, "completed")
        self.assertEqual(order.payments.filter(method=POS_METHOD, status="pending").count(), 1)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="kassa_pickup_pin_started", target_id=order.pk
            ).exists()
        )
        client.payments.create.assert_called_once()

    @patch(_CLIENT)
    def test_pickup_pin_start_al_betaald_409(self, mock_cls: MagicMock) -> None:
        order = self._pickup_order(total="6.00", payment_method="mollie")
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal("6.00"),
            status="paid",
            paid_at=timezone.now(),
        )
        resp = self._post(
            "/api/pickup/pin/start/", {"order_id": order.pk, "idempotency_key": str(uuid4())}
        )
        self.assertEqual(resp.status_code, 409)
        mock_cls.assert_not_called()

    @patch(_CLIENT)
    def test_pickup_pin_start_zonder_gekozen_terminal_400(self, mock_cls: MagicMock) -> None:
        self.device.selected_terminal = None
        self.device.save(update_fields=["selected_terminal"])
        order = self._pickup_order(total="6.00")
        resp = self._post(
            "/api/pickup/pin/start/", {"order_id": order.pk, "idempotency_key": str(uuid4())}
        )
        self.assertEqual(resp.status_code, 400)
        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)

    def test_pickup_pin_start_zonder_cashier_rol_403(self) -> None:
        User.objects.create_user(username="geenrol2", password="pw")  # noqa: S106
        client = Client()
        client.login(username="geenrol2", password="pw")
        client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token
        order = self._pickup_order()
        resp = self._post(
            "/api/pickup/pin/start/",
            {"order_id": order.pk, "idempotency_key": str(uuid4())},
            client=client,
        )
        self.assertEqual(resp.status_code, 403)
