"""Tests voor de Online (QR) betaling aan de toonbank (COMMIT_4b)."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.services.checkout import (
    QrCancelError,
    QrStartResult,
    cancel_qr_sale,
    start_qr_sale,
)
from orders.models import FreeLinePreset, Order
from payments.services import PaymentService
from products.models import Product, ProductPrice

_MOLLIE_ID = "tr_kassa_qr_1"
_RECEIPT_PATH = "orders.services.receipt.enqueue_receipt"


def _mollie_create_mock() -> MagicMock:
    m = MagicMock()
    m.id = _MOLLIE_ID
    m.checkout_url = "https://checkout.mollie.test/abc"
    return m


def _mollie_paid_mock() -> MagicMock:
    m = MagicMock()
    m.status = "paid"
    m.id = _MOLLIE_ID
    m.method = "ideal"
    m.paid_at = "2026-03-01T12:00:00+00:00"
    return m


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class QrSaleServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _lines(self, qty: int = 2) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": qty}]

    def _start(self, mock_cls: MagicMock, receipt_email: str = "") -> QrStartResult:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        client.payments.get.return_value = _mollie_paid_mock()
        mock_cls.return_value = client
        return start_qr_sale(
            tenant=self.tenant,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            receipt_email=receipt_email,
        )

    @patch("payments.services.MollieClient")
    def test_start_creates_unpaid_order_with_qr(self, mock_cls: MagicMock) -> None:
        result = self._start(mock_cls)
        order = result.order
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.payment_method, "mollie")
        self.assertNotEqual(order.status, "completed")  # nog niet betaald
        self.assertIn("checkout.mollie.test", result.checkout_url)
        self.assertTrue(result.qr_data_uri.startswith("data:image/svg+xml"))
        self.assertEqual(order.payments.filter(mollie_payment_id=_MOLLIE_ID).count(), 1)

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_webhook_paid_completes_and_sends_bon(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        result = self._start(mock_cls, receipt_email="klant@example.com")
        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "completed")
        mock_receipt.assert_called_once()

    @patch("payments.services.MollieClient")
    def test_no_webhook_means_not_paid(self, mock_cls: MagicMock) -> None:
        result = self._start(mock_cls)
        result.order.refresh_from_db()
        self.assertNotEqual(result.order.status, "completed")
        self.assertFalse(result.order.payments.filter(status="paid").exists())

    @patch("payments.services.MollieClient")
    def test_cancel_unpaid_order(self, mock_cls: MagicMock) -> None:
        result = self._start(mock_cls)
        cancel_qr_sale(tenant=self.tenant, order_id=result.order.pk)
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "cancelled")

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_cancel_paid_order_refused(self, mock_cls: MagicMock, _mock_receipt: MagicMock) -> None:
        result = self._start(mock_cls)
        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)
        with self.assertRaises(QrCancelError):
            cancel_qr_sale(tenant=self.tenant, order_id=result.order.pk)

    @patch("payments.services.MollieClient")
    def test_redirect_url_krijgt_tracking_token(self, mock_cls: MagicMock) -> None:
        """Mollie krijgt /betaald/<token>/ als redirect, niet de kale basis."""
        result = self._start(mock_cls)
        payload = mock_cls.return_value.payments.create.call_args[0][0]
        self.assertEqual(
            payload["redirectUrl"],
            f"https://kassa.test/betaald/{result.order.tracking_token}/",
        )

    @patch("payments.services.MollieClient")
    def test_idempotent_retry_zelfde_token_url_geen_tweede_mollie_call(
        self, mock_cls: MagicMock
    ) -> None:
        """Dubbelklik: geen tweede order/payment, de token-URL van de eerste call geldt."""
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        key = uuid4()
        first = start_qr_sale(
            tenant=self.tenant,
            lines=self._lines(1),
            idempotency_key=key,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
        )
        second = start_qr_sale(
            tenant=self.tenant,
            lines=self._lines(1),
            idempotency_key=key,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
        )
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.order.pk, second.order.pk)
        self.assertEqual(client.payments.create.call_count, 1)
        payload = client.payments.create.call_args[0][0]
        self.assertEqual(
            payload["redirectUrl"],
            f"https://kassa.test/betaald/{first.order.tracking_token}/",
        )

    @patch("payments.services.MollieClient")
    def test_token_round_trip_naar_juiste_order(self, mock_cls: MagicMock) -> None:
        """Het token uit de redirect-URL resolved naar precies deze order."""
        result = self._start(mock_cls)
        token = str(result.order.tracking_token)
        self.assertEqual(Order.get_by_tracking_token(token, self.tenant), result.order)
        self.assertIsNone(Order.get_by_tracking_token(str(uuid4()), self.tenant))


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class QrTokenIsolationTests(TwoTenantTestCase):
    """Token van tenant A resolved niet onder tenant B."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    @patch("payments.services.MollieClient")
    def test_token_resolved_niet_onder_andere_tenant(self, mock_cls: MagicMock) -> None:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        result = start_qr_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 1}],
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
        )
        token = str(result.order.tracking_token)
        self.assertEqual(Order.get_by_tracking_token(token, self.tenant), result.order)
        self.assertIsNone(Order.get_by_tracking_token(token, self.other_tenant))


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class QrViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

    def _payload(self) -> dict[str, object]:
        return {
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "idempotency_key": str(uuid4()),
        }

    @patch("payments.services.MollieClient")
    def test_cashier_qr_start(self, mock_cls: MagicMock) -> None:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        resp = self.cashier_client.post(
            "/api/qr/start/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("checkout.mollie.test", body["checkout_url"])
        self.assertTrue(body["qr_data_uri"].startswith("data:image/svg+xml"))
        self.assertTrue(
            Order.objects.filter(pk=body["order_id"]).exclude(status="completed").exists()
        )

    @patch("payments.services.MollieClient")
    def test_qr_start_met_vrij_bedrag(self, mock_cls: MagicMock) -> None:
        """Regressie 25 juli 2026: een los bedrag in het mandje gaf een 502 ("netwerkfout").

        De buitendeur liet de vrije regel door, het QR-pad greep naar
        ``line["product_id"]`` en klapte eruit. Dit is de exacte call van de kassa.
        """
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )

        resp = self.cashier_client.post(
            "/api/qr/start/",
            data=json.dumps(
                {
                    "lines": [
                        {"product_id": self.product.pk, "quantity": 1},
                        {
                            "free_amount": "2.50",
                            "preset_id": preset.pk,
                            "description": "Statiegeld",
                        },
                    ],
                    "idempotency_key": str(uuid4()),
                }
            ),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("checkout.mollie.test", body["checkout_url"])
        order = Order.objects.get(pk=body["order_id"])
        self.assertEqual(order.lines.count(), 2)
        self.assertEqual(order.total_incl_vat, Decimal("5.77"))

    def test_non_cashier_qr_start_forbidden(self) -> None:
        User.objects.create_user(username="norole3", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole3", password="pw")
        resp = client.post(
            "/api/qr/start/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)

    def test_betaald_route_tokenloos_blijft_werken(self) -> None:
        """De tokenloze fallback-route blijft publiek bereikbaar."""
        resp = Client().get("/betaald/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)

    def test_betaald_route_met_onbekend_token_geeft_404_kaart(self) -> None:
        """De token-route bestaat; een onbekend token geeft de nette 404-kaart."""
        resp = Client().get(f"/betaald/{uuid4()}/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 404)
        self.assertIn("niet (meer) geldig", resp.content.decode())
