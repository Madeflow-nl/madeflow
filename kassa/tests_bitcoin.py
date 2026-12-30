"""Tests voor het bitcoin-endpoint aan de toonbank (Lightning).

Dekt de buitendeur (serializer, rol, gate) en de foutvertaling van de view. De
business-kern zelf staat in ``orders/tests_services_counter_bitcoin_payment.py``;
hier gaat het om wat er over HTTP binnenkomt en teruggaat.

Alle node-calls zijn gemockt (determinisme-guardrail: geen live netwerk).
"""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment, TenantPaymentSettings
from payments.services_btcpay import BtcpayError
from products.models import Product, ProductPrice

_LINK = "lightning:lnbc18020n1p4g2mlu"
_CREATE = "payments.services_btcpay.BtcpayService.create_invoice"
_LINK_CALL = "payments.services_btcpay.BtcpayService.lightning_payment_details"


@override_settings(ALLOWED_HOSTS=["*"])
class _BitcoinViewTestBase(MadeFlowTestCase):
    """Kassier op een tenant met complete BTCPay-koppeling."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["domain", "bitcoin_enabled"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.cashier = User.objects.create_user(username="kassabtc", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassabtc", password="pw")

    def _payload(self) -> dict[str, object]:
        return {
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "idempotency_key": str(uuid4()),
        }

    def _post(self, payload: dict[str, object] | None = None, client: Client | None = None):  # type: ignore[no-untyped-def]
        return (client or self.cashier_client).post(
            "/api/bitcoin/start/",
            data=json.dumps(payload if payload is not None else self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def _payment_for(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total or Decimal("0.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id=f"BTC-{order.pk}",
        )


class BitcoinStartViewTests(_BitcoinViewTestBase):
    """Happy path en de responsvorm waar de kassa-UI op rekent."""

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_kassier_start_bitcoin_betaling(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")

        resp = self._post()

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["payment_link"], _LINK)
        self.assertTrue(body["qr_data_uri"].startswith("data:image/svg+xml"))
        # De verkoop is nog niet afgerond: dat doet de webhook.
        order = Order.objects.get(pk=body["order_id"])
        self.assertEqual(order.payment_method, "bitcoin")
        self.assertNotEqual(order.status, "completed")

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_dubbele_klik_levert_een_order(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")
        payload = self._payload()

        first = self._post(payload)
        second = self._post(payload)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["order_id"], second.json()["order_id"])
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 1)


class BitcoinStartGateTests(_BitcoinViewTestBase):
    """De poorten: rol, login, feature-vlag en koppeling."""

    def test_zonder_kassiersrol_geweigerd(self) -> None:
        User.objects.create_user(username="geenrol", password="pw")  # noqa: S106
        client = Client()
        client.login(username="geenrol", password="pw")

        resp = self._post(client=client)

        self.assertIn(resp.status_code, (302, 403))
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)

    def test_zonder_login_geweigerd(self) -> None:
        resp = self._post(client=Client())

        self.assertIn(resp.status_code, (302, 403))
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)

    def test_tenant_met_bitcoin_uit_geweigerd(self) -> None:
        self.tenant.bitcoin_enabled = False
        self.tenant.save(update_fields=["bitcoin_enabled"])

        resp = self._post()

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)

    def test_tenant_zonder_koppeling_geweigerd(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(btcpay_api_key="")

        resp = self._post()

        # Geen node-call, geen order: fail-closed aan de voordeur.
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)


class BitcoinStartErrorTests(_BitcoinViewTestBase):
    """Foutvertaling: de kassier krijgt altijd een leesbare melding."""

    def test_ongeldige_json_geeft_400(self) -> None:
        resp = self.cashier_client.post(
            "/api/bitcoin/start/",
            data="{niet: json",
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

        self.assertEqual(resp.status_code, 400)

    def test_lege_regels_geeft_400(self) -> None:
        resp = self._post({"lines": [], "idempotency_key": str(uuid4())})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)

    @patch(_CREATE, side_effect=BtcpayError("node plat"))
    def test_node_plat_geeft_502(self, mock_create: MagicMock) -> None:
        resp = self._post()

        self.assertEqual(resp.status_code, 502)
        self.assertIn("detail", resp.json())
        self.assertEqual(Payment.objects.count(), 0)

    @patch(_LINK_CALL, side_effect=BtcpayError("geen lightning"))
    @patch(_CREATE)
    def test_lightning_onbeschikbaar_geeft_502_geen_lege_qr(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")

        resp = self._post()

        # Liever een nette fout dan een QR die nergens heen gaat.
        self.assertEqual(resp.status_code, 502)


class BitcoinInboundRoomTests(_BitcoinViewTestBase):
    """De grendel als het Lightning-kanaal vol zit."""

    def _set_room(self, sats: int | None, rate: str = "55514.1") -> None:
        from orders.services.counter_bitcoin_payment import RATE_KEY

        settings_obj = TenantPaymentSettings.objects.get(tenant=self.tenant)
        settings_obj.btcpay_inbound_sats = sats
        settings_obj.save(update_fields=["btcpay_inbound_sats"])
        if sats is not None:
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                payment_method="bitcoin",
                order_date=timezone.now(),
                total=Decimal("1.00"),
            )
            Payment.objects.create(
                order=order,
                amount=Decimal("1.00"),
                status="paid",
                method="bitcoin",
                btcpay_invoice_id="BTC-RATE",
                metadata={RATE_KEY: rate},
            )

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_ruimte_over_laat_betaling_door(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")
        self._set_room(1_000_000)

        self.assertEqual(self._post().status_code, 200)

    def test_kanaal_vol_weigert_met_melding(self) -> None:
        self._set_room(0)

        resp = self._post()

        # Liever nu weigeren dan de klant een QR laten scannen die niet betaald kan
        # worden.
        self.assertEqual(resp.status_code, 409)
        self.assertIn("pin of contant", resp.json()["detail"])
        self.assertEqual(Payment.objects.filter(status="pending").count(), 0)

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_onbekende_ruimte_blokkeert_niet(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")
        self._set_room(None)

        # Nooit gemeten (geen node-sleutel): geen oordeel, gewoon proberen.
        self.assertEqual(self._post().status_code, 200)
