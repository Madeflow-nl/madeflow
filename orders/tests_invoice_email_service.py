"""Tests for invoice email service + payment webhook."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.core.files.base import ContentFile
from django.test import Client as TestClient
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from core.test_utils import TempMediaMixin
from orders.models import Invoice, Order
from orders.services.invoice_email import (
    MOLLIE_PAYMENT_TIMEOUT,
    create_invoice_payment_link,
    send_invoice_email,
)


class CreatePaymentLinkTests(MadeFlowTestCase):
    """Tests voor create_invoice_payment_link()."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        today = date.today()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0050",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            recipient_snapshot={"person": "Test", "email": "test@example.com"},
        )

    def test_no_mollie_key_returns_none(self) -> None:
        """Without Mollie API key, returns None gracefully."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.settings(MOLLIE_API_KEY=""):
            result = create_invoice_payment_link(self.invoice)
        self.assertIsNone(result)

    @patch("mollie.api.client.Client")
    def test_global_key_without_tenant_key_never_calls_provider(
        self, mock_mollie_cls: MagicMock
    ) -> None:
        """Alleen een globale key: None, geen providercall en geen opgeslagen link."""
        mock_mollie_cls.return_value.payment_links.create.return_value = {
            "id": "pl_test",
            "_links": {"paymentLink": {"href": "https://paymentlink.mollie.com/new"}},
        }
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.settings(MOLLIE_API_KEY="test_platform_only"):
            result = create_invoice_payment_link(self.invoice)
        mock_mollie_cls.assert_not_called()
        self.assertIsNone(result)
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.payment_link_url)
        self.assertFalse(self.invoice.mollie_payment_link_id)

    def test_idempotent_returns_existing_url(self) -> None:
        """If payment_link_url already set, returns it without API call."""
        self.invoice.payment_link_url = "https://paymentlink.mollie.com/existing"
        self.invoice.save(update_fields=["payment_link_url"])

        result = create_invoice_payment_link(self.invoice)
        self.assertEqual(result, "https://paymentlink.mollie.com/existing")

    @patch("mollie.api.client.Client")
    def test_mollie_api_error_returns_none(self, mock_mollie_cls: MagicMock) -> None:
        """If Mollie API call fails, returns None gracefully."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.side_effect = Exception("API error")

        with self.settings(MOLLIE_API_KEY="test_key_123", BASE_URL="https://test.com"):
            result = create_invoice_payment_link(self.invoice)
        self.assertIsNone(result)

    @patch("mollie.api.client.Client")
    def test_client_constructed_with_timeout(self, mock_mollie_cls: MagicMock) -> None:
        """De Mollie-client wordt expliciet met een bounded timeout geconstrueerd."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = {
            "id": "pl_test",
            "_links": {"paymentLink": {"href": "https://paymentlink.mollie.com/new"}},
        }

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            create_invoice_payment_link(self.invoice)

        mock_mollie_cls.assert_called_once_with(timeout=MOLLIE_PAYMENT_TIMEOUT)

    @patch("mollie.api.client.Client")
    def test_mollie_timeout_returns_none(self, mock_mollie_cls: MagicMock) -> None:
        """Een Mollie-timeout faalt soft (None), geen exception die de cron stalt."""
        from requests.exceptions import Timeout

        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.side_effect = Timeout("read timed out")

        with self.settings(MOLLIE_API_KEY="test_key_123"):
            result = create_invoice_payment_link(self.invoice)
        self.assertIsNone(result)

    @patch("mollie.api.client.Client")
    def test_webhook_url_uses_tenant_host_not_global_site_url(
        self, mock_mollie_cls: MagicMock
    ) -> None:
        """De Mollie-webhook wijst naar de eigen shop-host van de tenant, nooit naar de
        globale SITE_URL. Regressie: SITE_URL stond op een verdwenen tenant, waardoor de
        webhook op een dode host landde en betaallink-betalingen niet als betaald
        binnenkwamen."""
        self.tenant.domain = "korenschoof.example"
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])
        self.invoice.tenant = self.tenant

        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        mock_client.payment_links.create.return_value = {
            "id": "pl_test",
            "_links": {"paymentLink": {"href": "https://paymentlink.mollie.com/new"}},
        }

        with self.settings(MOLLIE_API_KEY="test_key_123", SITE_URL="https://dode-host.example"):
            create_invoice_payment_link(self.invoice)

        payload = mock_client.payment_links.create.call_args.args[0]
        expected_host = self.tenant.get_shop_domain()
        self.assertEqual(
            payload["webhookUrl"],
            f"https://{expected_host}/api/payments/invoice-webhook/",
        )
        self.assertNotIn("dode-host.example", payload["webhookUrl"])


class SendInvoiceEmailTests(TempMediaMixin, MadeFlowTestCase):
    """Tests voor send_invoice_email()."""

    def setUp(self) -> None:
        super().setUp()
        today = date.today()

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("109.00"),
        )

        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0051",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            recipient_snapshot={
                "person": "Jan Bakker",
                "company": "Bakkerij Test",
                "email": "jan@example.com",
            },
        )
        self.order.invoice = self.invoice
        self.order.save(update_fields=["invoice"])

        # Pre-create PDF to avoid needing full PDF generation pipeline
        self.invoice.pdf_file.save("test.pdf", ContentFile(b"%PDF-test-content"), save=False)
        self.invoice.pdf_generated_at = timezone.now()
        self.invoice.save(update_fields=["pdf_file", "pdf_generated_at"])

    @patch("orders.services.invoice_email.create_invoice_payment_link", return_value=None)
    def test_send_email_happy_path(self, _mock_link: MagicMock) -> None:
        """Email is sent with PDF attachment and sent_at is set."""
        with self.settings(MOLLIE_API_KEY=""):
            result = send_invoice_email(self.invoice)

        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)

        sent = mail.outbox[0]
        self.assertIn("MF-2026-0051", sent.subject)
        self.assertEqual(sent.to, ["jan@example.com"])
        # Check PDF attachment
        self.assertEqual(len(sent.attachments), 1)
        filename, content, mimetype = sent.attachments[0]
        self.assertIn("MF-2026-0051", filename)
        self.assertEqual(mimetype, "application/pdf")

        # sent_at should be set
        self.invoice.refresh_from_db()
        self.assertIsNotNone(self.invoice.sent_at)

    def test_send_without_email_returns_false(self) -> None:
        """No email in snapshot returns False."""
        self.invoice.recipient_snapshot = {"person": "Test"}
        self.invoice.save(update_fields=["recipient_snapshot"])

        with self.settings(MOLLIE_API_KEY=""):
            result = send_invoice_email(self.invoice)

        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    @patch("orders.services.invoice_email.create_invoice_payment_link")
    def test_send_with_payment_link(self, mock_link: MagicMock) -> None:
        """Payment link URL appears in email body."""
        mock_link.return_value = "https://paymentlink.mollie.com/test"

        with self.settings(MOLLIE_API_KEY=""):
            result = send_invoice_email(self.invoice)

        self.assertTrue(result)
        sent = mail.outbox[0]
        # HTML alternative should contain the link
        html_body: str = sent.alternatives[0][0]  # type: ignore[union-attr,assignment]
        self.assertIn("https://paymentlink.mollie.com/test", html_body)


class SendInvoiceEmailIsPaidTests(TempMediaMixin, MadeFlowTestCase):
    """Tests voor send_invoice_email() met betaalde/onbetaalde factuur."""

    def setUp(self) -> None:
        super().setUp()
        today = date.today()

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("109.00"),
        )

        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0099",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            recipient_snapshot={
                "person": "Jan Bakker",
                "company": "Bakkerij Test",
                "email": "jan@example.com",
            },
        )
        self.order.invoice = self.invoice
        self.order.save(update_fields=["invoice"])

        self.invoice.pdf_file.save("test.pdf", ContentFile(b"%PDF-test-content"), save=False)
        self.invoice.pdf_generated_at = timezone.now()
        self.invoice.save(update_fields=["pdf_file", "pdf_generated_at"])

    @patch("orders.services.invoice_email.create_invoice_payment_link")
    def test_paid_invoice_skips_payment_link(self, mock_link: MagicMock) -> None:
        """Betaalde factuur: geen Mollie payment link aangemaakt."""
        self.invoice.is_paid = True
        self.invoice.paid_at = timezone.now()
        self.invoice.save(update_fields=["is_paid", "paid_at"])

        with self.settings(MOLLIE_API_KEY=""):
            result = send_invoice_email(self.invoice)

        self.assertTrue(result)
        mock_link.assert_not_called()
        self.assertEqual(len(mail.outbox), 1)

        # HTML moet geen "Betaal direct" bevatten
        html_body: str = mail.outbox[0].alternatives[0][0]  # type: ignore[union-attr,assignment]
        self.assertNotIn("Betaal direct", html_body)
        self.assertIn("reeds voldaan", html_body)

    @patch("orders.services.invoice_email.create_invoice_payment_link")
    def test_unpaid_invoice_creates_payment_link(self, mock_link: MagicMock) -> None:
        """Onbetaalde factuur: Mollie payment link wordt aangemaakt (bestaand gedrag)."""
        mock_link.return_value = "https://paymentlink.mollie.com/test"

        with self.settings(MOLLIE_API_KEY=""):
            result = send_invoice_email(self.invoice)

        self.assertTrue(result)
        mock_link.assert_called_once_with(self.invoice)
        self.assertEqual(len(mail.outbox), 1)

        html_body: str = mail.outbox[0].alternatives[0][0]  # type: ignore[union-attr,assignment]
        self.assertIn("Betaal direct", html_body)
        self.assertNotIn("reeds voldaan", html_body)


class InvoicePaymentWebhookTests(MadeFlowTestCase):
    """Tests voor /api/payments/invoice-webhook/ endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        today = date.today()

        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0053",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            mollie_payment_link_id="pl_test123",
            recipient_snapshot={"person": "Test", "email": "test@example.com"},
        )
        self.webhook_url = "/api/payments/invoice-webhook/"
        # Webhook uses unauthenticated client (CSRF exempt)
        self.anon_client = TestClient(enforce_csrf_checks=False)

    @patch("mollie.api.client.Client")
    def test_webhook_marks_paid(self, mock_mollie_cls: MagicMock) -> None:
        """Webhook with paid status sets is_paid and paid_at."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        # Echte PaymentLink-vorm: een dict met paidAt (geen verzonnen status-veld).
        mock_client.payment_links.get.return_value = {"paidAt": "2026-06-14T10:30:00+00:00"}

        with self.settings(MOLLIE_API_KEY="test_key"):
            resp = self.anon_client.post(self.webhook_url, {"id": "pl_test123"})

        self.assertEqual(resp.status_code, 200)
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertIsNotNone(self.invoice.paid_at)

    def test_webhook_idempotent(self) -> None:
        """Double webhook call for already-paid invoice returns 200."""
        self.invoice.is_paid = True
        self.invoice.paid_at = timezone.now()
        self.invoice.save(update_fields=["is_paid", "paid_at"])

        with self.settings(MOLLIE_API_KEY="test_key"):
            resp = self.anon_client.post(self.webhook_url, {"id": "pl_test123"})

        self.assertEqual(resp.status_code, 200)

    def test_webhook_unknown_id(self) -> None:
        """Unknown payment link ID returns 200 (no error to Mollie)."""
        resp = self.anon_client.post(self.webhook_url, {"id": "pl_unknown"})
        self.assertEqual(resp.status_code, 200)

    def test_webhook_empty_id(self) -> None:
        """Empty ID returns 200."""
        resp = self.anon_client.post(self.webhook_url, {})
        self.assertEqual(resp.status_code, 200)

    @patch("mollie.api.client.Client")
    def test_webhook_not_paid_status(self, mock_mollie_cls: MagicMock) -> None:
        """Webhook with non-paid status does not mark invoice as paid."""
        mock_client = MagicMock()
        mock_mollie_cls.return_value = mock_client
        # Echte PaymentLink-vorm: nog niet betaald = geen paidAt.
        mock_client.payment_links.get.return_value = {"paidAt": None}

        with self.settings(MOLLIE_API_KEY="test_key"):
            resp = self.anon_client.post(self.webhook_url, {"id": "pl_test123"})

        self.assertEqual(resp.status_code, 200)
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
