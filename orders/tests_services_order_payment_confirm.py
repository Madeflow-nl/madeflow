"""Tests voor de order-betaalverzoek-webhook + confirm-service.

Dekt de misbruikscenario's uit COMMIT_2: server-side check wint van de payload,
onbekende id faalt netjes (200), en de Mollie-call blijft tenant-gescoopt.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import Client as TestClient
from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order
from orders.services.order_payment_confirm import confirm_order_paid_from_mollie
from payments.models import Payment

_PAID_LINK = {"paidAt": "2026-07-05T10:30:00+00:00"}
_OPEN_LINK = {"paidAt": None}


def _make_order(tenant: Tenant, customer: Customer, **kwargs: Any) -> Order:
    defaults = {
        "tenant": tenant,
        "customer": customer,
        "status": "pending",
        "payment_method": "mollie",
        "order_date": timezone.now(),
        "total": Decimal("42.50"),
        "mollie_payment_link_id": "pl_order_abc",
    }
    defaults.update(kwargs)
    return Order.objects.create(**defaults)


class ConfirmOrderPaidFromMollieTests(MadeFlowTestCase):
    """Service-tests voor confirm_order_paid_from_mollie()."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = _make_order(self.tenant, self.customer)

    def test_no_mollie_key_returns_no_key(self) -> None:
        """Zonder Mollie-key: fail-closed, geen Payment, order blijft pending."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.settings(MOLLIE_API_KEY=""):
            result = confirm_order_paid_from_mollie(self.order)
        self.assertEqual(result, "no_key")
        self.assertFalse(self.order.payments.exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    @patch("mollie.api.client.Client")
    def test_global_key_without_tenant_key_never_calls_provider(self, mock_cls: MagicMock) -> None:
        """Alleen een globale key: fail-closed, geen providercall, Payment of transitie."""
        mock_cls.return_value.payment_links.get.return_value = _PAID_LINK
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.settings(MOLLIE_API_KEY="test_platform_only"):
            result = confirm_order_paid_from_mollie(self.order)
        mock_cls.assert_not_called()
        self.assertEqual(result, "no_key")
        self.assertFalse(self.order.payments.exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    def test_no_payment_link_returns_error(self) -> None:
        """Order zonder betaallink: fail-closed error."""
        self.order.mollie_payment_link_id = None
        self.order.save(update_fields=["mollie_payment_link_id"])
        with self.settings(MOLLIE_API_KEY="test_key"):
            result = confirm_order_paid_from_mollie(self.order)
        self.assertEqual(result, "error")

    @patch("mollie.api.client.Client")
    def test_not_paid_leaves_order_pending(self, mock_cls: MagicMock) -> None:
        """Mollie zegt niet-betaald (geen paidAt): geen Payment, geen transitie."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _OPEN_LINK

        with self.settings(MOLLIE_API_KEY="test_key"):
            result = confirm_order_paid_from_mollie(self.order)

        self.assertEqual(result, "not_paid")
        self.assertFalse(self.order.payments.exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    @patch("mollie.api.client.Client")
    def test_paid_records_payment_and_transitions(self, mock_cls: MagicMock) -> None:
        """Betaald: Payment vastgelegd, order processing, actie gelogd."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _PAID_LINK

        with self.settings(MOLLIE_API_KEY="test_key"):
            result = confirm_order_paid_from_mollie(self.order)

        self.assertEqual(result, "paid")
        payment = self.order.payments.get()
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.amount, Decimal("42.50"))
        self.assertEqual(payment.method, "mollie")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="betaalverzoek_betaald", target_id=self.order.pk
            ).exists()
        )

    @patch("mollie.api.client.Client")
    def test_idempotent_when_already_paid(self, mock_cls: MagicMock) -> None:
        """De betaling van deze link staat er al (webhook-herhaling): niets doen, geen call."""
        Payment.objects.create(
            order=self.order,
            status="paid",
            amount=Decimal("42.50"),
            method="mollie",
            metadata={"payment_link_id": self.order.mollie_payment_link_id},
        )
        with self.settings(MOLLIE_API_KEY="test_key"):
            result = confirm_order_paid_from_mollie(self.order)
        self.assertEqual(result, "already_paid")
        self.assertEqual(self.order.payments.count(), 1)
        mock_cls.assert_not_called()

    @patch("mollie.api.client.Client")
    def test_uses_tenant_mollie_key(self, mock_cls: MagicMock) -> None:
        """De Mollie-call gebruikt order.tenant's key (tenant-isolatie)."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _OPEN_LINK
        self.tenant.mollie_api_key = "live_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        with self.settings(MOLLIE_API_KEY="settings_fallback_key"):
            confirm_order_paid_from_mollie(self.order)

        mock_client.set_api_key.assert_called_once_with("live_tenant_key")

    @patch("mollie.api.client.Client")
    def test_paid_on_cancelled_order_logs_loud_no_transition(self, mock_cls: MagicMock) -> None:
        """Betaling op een reeds geannuleerde order (grens-race): luide error-log,
        geen stille transitie; de Payment wordt wel getraceerd."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _PAID_LINK
        cancelled = _make_order(self.tenant, self.customer, status="cancelled")

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            with self.assertLogs("orders.services.order_payment_confirm", level="ERROR") as logs:
                confirm_order_paid_from_mollie(cancelled)

        self.assertTrue(any("order_paid_after_cancellation" in m for m in logs.output))
        cancelled.refresh_from_db()
        self.assertEqual(cancelled.status, "cancelled")  # geen stille transitie
        self.assertTrue(cancelled.payments.filter(status="paid").exists())  # geld getraceerd


class OrderPaymentWebhookEndpointTests(MadeFlowTestCase):
    """Tests voor /api/payments/order-webhook/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = _make_order(self.tenant, self.customer)
        self.webhook_url = "/api/payments/order-webhook/"
        self.anon_client = TestClient(enforce_csrf_checks=False)

    @patch("mollie.api.client.Client")
    def test_webhook_paid_transitions(self, mock_cls: MagicMock) -> None:
        """Betaalde link: 200 + order processing."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _PAID_LINK

        with self.settings(MOLLIE_API_KEY="test_key"):
            resp = self.anon_client.post(self.webhook_url, {"id": "pl_order_abc"})

        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")

    @patch("mollie.api.client.Client")
    def test_webhook_payload_ignored_mollie_open_no_transition(self, mock_cls: MagicMock) -> None:
        """Server-side check wint: Mollie zegt open -> geen transitie."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _OPEN_LINK

        with self.settings(MOLLIE_API_KEY="test_key"):
            resp = self.anon_client.post(self.webhook_url, {"id": "pl_order_abc"})

        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    def test_webhook_unknown_id_returns_200(self) -> None:
        """Onbekende betaallink-id: 200, geen 500, order onaangeroerd."""
        resp = self.anon_client.post(self.webhook_url, {"id": "pl_unknown"})
        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "pending")

    def test_webhook_empty_id_returns_200(self) -> None:
        """Lege id: 200."""
        resp = self.anon_client.post(self.webhook_url, {})
        self.assertEqual(resp.status_code, 200)


class BetaaldBedragVanDeLinkTests(MadeFlowTestCase):
    """De boeking volgt het bedrag van de link, niet het ordertotaal van nu.

    Beveiligingscheck 16 nov 2026: een klant hoogde een betaalverzoek-order op en
    betaalde daarna de oude link; het hogere totaal stond als volledig betaald.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = _make_order(self.tenant, self.customer, total=Decimal("34.00"))

    def _bevestig(self, link: dict[str, Any]) -> Payment:
        with patch("mollie.api.client.Client") as mock_cls:
            mock_cls.return_value.payment_links.get.return_value = link
            self.assertEqual(confirm_order_paid_from_mollie(self.order), "paid")
        return self.order.payments.get(status="paid")

    def test_opgehoogde_order_boekt_alleen_het_betaalde_bedrag(self) -> None:
        betaling = self._bevestig({**_PAID_LINK, "amount": {"currency": "EUR", "value": "20.00"}})
        self.assertEqual(betaling.amount, Decimal("20.00"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_difference, Decimal("14.00"))
        self.assertIn("14.00 bij te betalen", self.order.packing_slip_payment_text)

    def test_gelijk_bedrag_laat_geen_verschil_zien(self) -> None:
        betaling = self._bevestig({**_PAID_LINK, "amount": {"currency": "EUR", "value": "34.00"}})
        self.assertEqual(betaling.amount, Decimal("34.00"))
        self.order.refresh_from_db()
        self.assertIsNone(self.order.payment_difference)

    def test_onleesbaar_bedrag_valt_terug_op_het_ordertotaal_en_logt(self) -> None:
        for link in (
            dict(_PAID_LINK),
            {**_PAID_LINK, "amount": {"currency": "USD", "value": "20.00"}},
            {**_PAID_LINK, "amount": {"currency": "EUR", "value": "geen getal"}},
            {**_PAID_LINK, "amount": {"currency": "EUR", "value": "0.00"}},
        ):
            with self.subTest(link=link):
                self.order.payments.all().delete()
                Order.objects.filter(pk=self.order.pk).update(status="pending")
                self.order.refresh_from_db()
                with self.assertLogs(
                    "orders.services.order_payment_confirm", level="ERROR"
                ) as logs:
                    betaling = self._bevestig(link)
                self.assertEqual(betaling.amount, Decimal("34.00"))
                self.assertIn("order_confirm_link_amount_unreadable", logs.output[0])
