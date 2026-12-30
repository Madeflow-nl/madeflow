"""Tests voor de order-betaallink-service (create_order_payment_link)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.invoice_email import MOLLIE_PAYMENT_TIMEOUT
from orders.services.order_payment_link import create_order_payment_link

_MOLLIE_OK = {
    "id": "pl_order_test",
    "_links": {"paymentLink": {"href": "https://paymentlink.mollie.com/order-new"}},
}


class CreateOrderPaymentLinkTests(MadeFlowTestCase):
    """Tests voor create_order_payment_link()."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="not_paid",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal("42.50"),
        )

    def test_no_mollie_key_returns_none(self) -> None:
        """Zonder Mollie-key: None, geen side-effect (fail-closed)."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.settings(MOLLIE_API_KEY=""):
            result = create_order_payment_link(self.order)
        self.assertIsNone(result)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_link_url, "")
        self.assertIsNone(self.order.mollie_payment_link_id)

    def test_global_key_without_tenant_key_never_calls_provider_or_writes(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with (
            self.settings(MOLLIE_API_KEY="test_platform_only"),
            patch("mollie.api.client.Client") as client,
        ):
            client.return_value.payment_links.create.return_value = _MOLLIE_OK
            result = create_order_payment_link(self.order)
        client.assert_not_called()
        self.assertIsNone(result)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_link_url, "")
        self.assertIsNone(self.order.mollie_payment_link_id)

    def test_zero_total_returns_none(self) -> None:
        """Ordertotaal 0: geen zinloze link, None (fail-closed)."""
        self.order.total = Decimal("0.00")
        self.order.save(update_fields=["total"])
        with self.settings(MOLLIE_API_KEY="test_key_123"):
            result = create_order_payment_link(self.order)
        self.assertIsNone(result)

    def test_idempotent_returns_existing_url(self) -> None:
        """Bestaat er al een link, dan die terug zonder API-call."""
        self.order.payment_link_url = "https://paymentlink.mollie.com/existing"
        self.order.save(update_fields=["payment_link_url"])
        with patch("mollie.api.client.Client") as mock_cls:
            result = create_order_payment_link(self.order)
        self.assertEqual(result, "https://paymentlink.mollie.com/existing")
        mock_cls.assert_not_called()

    @patch("mollie.api.client.Client")
    def test_happy_path_saves_fields(self, mock_mollie_cls: MagicMock) -> None:
        """Link aanmaken slaat URL + Mollie-id op de order op."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            result = create_order_payment_link(self.order)

        self.assertEqual(result, "https://paymentlink.mollie.com/order-new")
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_link_url, "https://paymentlink.mollie.com/order-new")
        self.assertEqual(self.order.mollie_payment_link_id, "pl_order_test")
        mock_mollie_cls.assert_called_once_with(timeout=MOLLIE_PAYMENT_TIMEOUT)

    @patch("mollie.api.client.Client")
    def test_amount_and_description_from_order(self, mock_mollie_cls: MagicMock) -> None:
        """Bedrag = ordertotaal, description = ordernummer (onderscheidbaar)."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            create_order_payment_link(self.order)

        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertEqual(payload["amount"], {"currency": "EUR", "value": "42.50"})
        self.assertEqual(payload["description"], f"Bestelling {self.order.order_number}")

    @patch("mollie.api.client.Client")
    def test_link_has_expiry_matching_order_expiry_days(self, mock_mollie_cls: MagicMock) -> None:
        """De link krijgt een expiresAt (~order_expiry_days) zodat 'ie niet na
        annulering betaalbaar blijft (geen betaald-maar-geannuleerde wees-order)."""
        from datetime import datetime

        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK
        self.tenant.order_expiry_days = 3
        self.tenant.save(update_fields=["order_expiry_days"])

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            create_order_payment_link(self.order)

        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertIn("expiresAt", payload)
        expires = datetime.fromisoformat(payload["expiresAt"])
        delta_days = (expires - timezone.now()).total_seconds() / 86400
        self.assertAlmostEqual(delta_days, 3, delta=0.1)

    @patch("mollie.api.client.Client")
    def test_expiry_has_no_microseconds(self, mock_mollie_cls: MagicMock) -> None:
        """Mollie weigert een expiresAt met microseconden ("The expire date is
        invalid"); de link moet op hele seconden in ISO-vorm meegaan."""
        from datetime import UTC, datetime

        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK
        self.tenant.order_expiry_days = 3
        self.tenant.save(update_fields=["order_expiry_days"])
        nu = datetime(2026, 10, 20, 10, 43, 33, 596123, tzinfo=UTC)
        # Bij het aanmaken van de order is created_at gelijk aan nu.
        Order.objects.filter(pk=self.order.pk).update(created_at=nu)
        self.order.refresh_from_db()

        with (
            self.settings(MOLLIE_API_KEY="test_key_123"),
            patch("orders.services.order_payment_link.timezone.now", return_value=nu),
        ):
            create_order_payment_link(self.order)

        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertEqual(payload["expiresAt"], "2026-10-23T10:43:33+00:00")

    @patch("mollie.api.client.Client")
    def test_uses_tenant_mollie_key(self, mock_mollie_cls: MagicMock) -> None:
        """De key komt uit order.tenant, niet uit settings-fallback (tenant-scoping)."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK
        self.tenant.mollie_api_key = "live_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        with self.settings(MOLLIE_API_KEY="settings_fallback_key"):
            create_order_payment_link(self.order)

        mock_client.set_api_key.assert_called_once_with("live_tenant_key")

    @patch("mollie.api.client.Client")
    def test_mollie_error_returns_none(self, mock_mollie_cls: MagicMock) -> None:
        """Een Mollie-fout faalt soft (None), geen halve staat."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.side_effect = Exception("API error")

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            result = create_order_payment_link(self.order)

        self.assertIsNone(result)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_link_url, "")


class OrderPaymentLinkTerugPadTests(MadeFlowTestCase):
    """``terug_pad``: na betalen terug naar een pagina in de eigen winkel (retourlabel)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="not_paid",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal("42.50"),
        )

    @patch("mollie.api.client.Client")
    def test_terug_pad_en_standaard(self, mock_mollie_cls: MagicMock) -> None:
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(domain="winkel.example")
        self.order.refresh_from_db()
        shop = self.order.tenant.get_shop_domain()
        with self.settings(MOLLIE_API_KEY="test_key_123"):
            create_order_payment_link(self.order, terug_pad="/bestelling/abc/")
        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertEqual(payload["redirectUrl"], f"https://{shop}/bestelling/abc/")
        Order.objects.filter(pk=self.order.pk).update(payment_link_url="")
        self.order.refresh_from_db()
        with self.settings(MOLLIE_API_KEY="test_key_123"):
            create_order_payment_link(self.order, terug_pad="https://evil.example/")
        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertEqual(payload["redirectUrl"], f"https://{shop}/")

    @patch("mollie.api.client.Client")
    def test_webhook_op_tenant_host_niet_site_url(self, mock_mollie_cls: MagicMock) -> None:
        """De webhook landt op de eigen shop-host van de tenant; SITE_URL wees op prod
        naar een dode host, waardoor een betaling nooit als betaald binnenkwam.
        Zonder eigen domein gaat hij naar <slug>.madeflow.nl, nooit naar SITE_URL."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = _MOLLIE_OK
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(domain="winkel.example")
        self.order.refresh_from_db()
        shop = self.order.tenant.get_shop_domain()
        with self.settings(MOLLIE_API_KEY="test_key_123", SITE_URL="https://dood.example"):
            create_order_payment_link(self.order)
        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertEqual(payload["webhookUrl"], f"https://{shop}/api/payments/order-webhook/")

        type(self.tenant).objects.filter(pk=self.tenant.pk).update(domain="")
        Order.objects.filter(pk=self.order.pk).update(payment_link_url="")
        self.order.refresh_from_db()
        with self.settings(MOLLIE_API_KEY="test_key_123", SITE_URL="https://dood.example"):
            create_order_payment_link(self.order)
        payload = mock_client.payment_links.create.call_args[0][0]
        self.assertEqual(
            payload["webhookUrl"],
            f"https://{self.tenant.slug}.madeflow.nl/api/payments/order-webhook/",
        )
