"""Tests voor render_invoice_send: de queue-renderer voor de factuurmail + PDF-bijlage.

DB- en media-backed (echte Invoice met gepersisteerde PDF). Hergebruikt
InvoiceServiceTestBase voor de tenant/brandkit/customer/product-fixtures.
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.utils import timezone

from core.test_utils import TempMediaMixin
from notifications.email_queue._renderers import render_invoice_reminder, render_invoice_send
from notifications.exceptions import MailgunPermanent
from orders.models import Invoice
from orders.services.invoice_email import _build_invoice_email_context
from orders.services.invoice_service import create_invoice_for_orders
from orders.tests_invoice_service import InvoiceServiceTestBase


class RenderInvoiceSendTests(TempMediaMixin, InvoiceServiceTestBase):
    """De invoice_send-renderer levert mail + PDF-bijlage en is fail-closed."""

    def _invoice(self, *, with_pdf: bool = True) -> Invoice:
        order = self._create_order_with_lines(status="completed", payment_method="on_account")
        invoice = create_invoice_for_orders([order], self.tenant)
        if with_pdf:
            invoice.pdf_file.save("stored.pdf", ContentFile(b"%PDF-1.4 fake-bytes"), save=True)
        return invoice

    def test_returns_mail_with_pdf_attachment(self) -> None:
        invoice = self._invoice()

        subject, html_body, plain_body, from_email, attachment = render_invoice_send(
            self.tenant.id, {"invoice_id": invoice.id}
        )

        self.assertIn(invoice.invoice_number, subject)
        self.assertIn(self.tenant.name, subject)
        self.assertTrue(html_body)
        self.assertTrue(plain_body)
        self.assertTrue(from_email)

        filename, content, mimetype = attachment
        self.assertEqual(filename, f"factuur-{invoice.invoice_number}.pdf")
        self.assertEqual(content, b"%PDF-1.4 fake-bytes")
        self.assertEqual(mimetype, "application/pdf")

    def test_missing_invoice_id_raises_permanent(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_invoice_send(self.tenant.id, {})

    def test_queue_mail_keeps_direct_debit_notice_without_payment_button(self) -> None:
        invoice = self._invoice()
        with patch(
            "payments.services_direct_debit.invoice_will_be_debited", return_value=True
        ) as debit_rule:
            _, html, plain, _, attachment = render_invoice_send(
                self.tenant.pk, {"invoice_id": invoice.pk}
            )
        debit_rule.assert_called_once_with(invoice)
        self.assertIn("automatisch van je rekening afgeschreven", html)
        self.assertIn("automatisch van je rekening afgeschreven", plain)
        self.assertNotIn("Betaal direct", html)
        self.assertEqual(attachment[1], b"%PDF-1.4 fake-bytes")

    def test_missing_pdf_raises_permanent(self) -> None:
        """Fail-closed: zonder gepersisteerde PDF gaat er geen mail zonder bijlage uit."""
        invoice = self._invoice(with_pdf=False)
        with self.assertRaises(MailgunPermanent):
            render_invoice_send(self.tenant.id, {"invoice_id": invoice.id})

    def test_wrong_tenant_raises_permanent(self) -> None:
        """Tenant-isolatie: een invoice opvragen met een ander tenant_id -> niet gevonden."""
        invoice = self._invoice()
        other_tenant_id = self.tenant.id + 999
        with self.assertRaises(MailgunPermanent):
            render_invoice_send(other_tenant_id, {"invoice_id": invoice.id})

    def test_uses_persisted_payment_link_no_mollie_call(self) -> None:
        """De renderer leest payment_link_url van de invoice; geen Mollie-call in de worker."""
        invoice = self._invoice()
        invoice.payment_link_url = "https://paylink.example/abc"
        invoice.save(update_fields=["payment_link_url", "updated_at"])

        # Mag niet crashen en moet renderen met de opgeslagen link in de html.
        _subject, html_body, _plain, _from, _attachment = render_invoice_send(
            self.tenant.id, {"invoice_id": invoice.id}
        )
        self.assertIn("paylink.example/abc", html_body)

    def test_bitcoin_tenant_krijgt_betaalpagina_zonder_node_ping(self) -> None:
        """Queue-pad: URL uit het opgeslagen token, geen BTCPay-call in de worker."""
        from unittest.mock import patch

        from orders.services.invoice_pay_page import build_invoice_pay_url
        from payments.models import TenantPaymentSettings

        invoice = self._invoice()
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

        with patch("payments.services_btcpay.BtcpayService.health_ok") as mock_health:
            _subject, html_body, _plain, _from, _attachment = render_invoice_send(
                self.tenant.id, {"invoice_id": invoice.id}
            )

        mock_health.assert_not_called()
        self.assertIn(build_invoice_pay_url(invoice), html_body)


class RenderInvoiceReminderTests(InvoiceServiceTestBase):
    """De invoice_reminder-renderer levert per trede de juiste mail, fail-closed."""

    def _invoice(self) -> Invoice:
        order = self._create_order_with_lines(status="completed", payment_method="on_account")
        invoice = create_invoice_for_orders([order], self.tenant)
        invoice.sent_at = timezone.now()
        invoice.due_date = timezone.localdate() - timedelta(days=5)
        invoice.save(update_fields=["sent_at", "due_date", "updated_at"])
        return invoice

    def test_first_reminder_has_crossing_clause(self) -> None:
        invoice = self._invoice()

        subject, html_body, plain_body, from_email = render_invoice_reminder(
            self.tenant.id, {"invoice_id": invoice.id, "reminder_stage": 1}
        )

        self.assertEqual(subject, f"Betalingsherinnering factuur {invoice.invoice_number}")
        self.assertIn("gekruist", html_body)
        self.assertIn("gekruist", plain_body)
        self.assertTrue(from_email)

    def test_second_reminder_refers_to_earlier_one(self) -> None:
        invoice = self._invoice()

        subject, html_body, _plain, _from = render_invoice_reminder(
            self.tenant.id, {"invoice_id": invoice.id, "reminder_stage": 2}
        )

        self.assertEqual(subject, f"Tweede betalingsherinnering factuur {invoice.invoice_number}")
        self.assertIn("al een herinnering", html_body)

    def test_dunning_states_the_term_and_stays_reachable(self) -> None:
        invoice = self._invoice()

        subject, html_body, _plain, _from = render_invoice_reminder(
            self.tenant.id, {"invoice_id": invoice.id, "reminder_stage": 3}
        )

        self.assertEqual(subject, f"Aanmaning factuur {invoice.invoice_number}")
        self.assertIn("binnen 14 dagen", html_body)
        self.assertIn("betalingsregeling", html_body)
        self.assertIn("gekruist", html_body)

    def test_days_overdue_computed_at_send_time(self) -> None:
        invoice = self._invoice()

        _subject, html_body, _plain, _from = render_invoice_reminder(
            self.tenant.id, {"invoice_id": invoice.id, "reminder_stage": 1}
        )

        self.assertIn("5 dagen", html_body)

    def test_unknown_stage_raises_permanent(self) -> None:
        invoice = self._invoice()
        with self.assertRaises(MailgunPermanent):
            render_invoice_reminder(self.tenant.id, {"invoice_id": invoice.id, "reminder_stage": 9})

    def test_missing_stage_raises_permanent(self) -> None:
        invoice = self._invoice()
        with self.assertRaises(MailgunPermanent):
            render_invoice_reminder(self.tenant.id, {"invoice_id": invoice.id})

    def test_wrong_tenant_raises_permanent(self) -> None:
        """Tenant-isolatie: een factuur van een andere tenant wordt niet gevonden."""
        invoice = self._invoice()
        with self.assertRaises(MailgunPermanent):
            render_invoice_reminder(
                self.tenant.id + 999, {"invoice_id": invoice.id, "reminder_stage": 1}
            )


class InvoiceEmailDateLanguageTests(InvoiceServiceTestBase):
    """Datums in klantmails staan in het Nederlands.

    Regressie: de context-builder gebruikte ``strftime("%-d %B %Y")``, dat de
    C-locale volgt en dus "11 June 2026" opleverde in echte klantmails. Nu via
    ``date_format`` van Django, dat de projecttaal (nl-nl) volgt.
    """

    def _invoice(self) -> Invoice:
        order = self._create_order_with_lines(status="completed", payment_method="on_account")
        invoice = create_invoice_for_orders([order], self.tenant)
        invoice.invoice_date = date(2026, 6, 11)
        invoice.due_date = date(2026, 6, 25)
        invoice.sent_at = timezone.now()
        invoice.save(update_fields=["invoice_date", "due_date", "sent_at", "updated_at"])
        return invoice

    def test_context_dates_are_dutch(self) -> None:
        ctx = _build_invoice_email_context(self._invoice())
        self.assertEqual(ctx["invoice_date"], "11 juni 2026")
        self.assertEqual(ctx["due_date"], "25 juni 2026")

    def test_reminder_body_shows_dutch_month(self) -> None:
        invoice = self._invoice()
        _subject, html_body, plain_body, _from = render_invoice_reminder(
            self.tenant.id, {"invoice_id": invoice.id, "reminder_stage": 1}
        )
        self.assertIn("11 juni 2026", html_body)
        self.assertIn("25 juni 2026", plain_body)
        self.assertNotIn("June", html_body)
