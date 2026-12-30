"""Factuurmail zonder betaalknop bij automatische incasso (COMMIT_12).

De factuurmail is de vooraankondiging van de afschrijving. Een betaalknop zou de
klant laten dubbelbetalen, dus die valt weg en er komt een regel voor in de
plaats. De beslisregel is dezelfde functie als die van de afschrijving zelf,
zodat de mail nooit iets anders belooft dan wat er twee dagen later gebeurt.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice, Order
from payments.models import DirectDebitMandate
from payments.services_direct_debit import invoice_will_be_debited

_LINK = "orders.services.invoice_email.create_invoice_payment_link"
VANDAAG = date(2026, 5, 6)


class InvoiceMailDirectDebitVariantTests(FrozenTimeMixin, MadeFlowTestCase):
    """Met een geldige machtiging geen knop, zonder machtiging alles zoals altijd."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.iban = "NL02ABNA0123456789"
        self.tenant.save(update_fields=["direct_debit_enabled", "iban"])
        self.customer.mollie_customer_id = "cst_abc"
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["mollie_customer_id", "email"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0001",
            total_excl_vat=Decimal("48.60"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("48.60"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=14),
            recipient_snapshot={"email": "marieke@example.com", "person": "Marieke de Vries"},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("48.60"),
            invoice=self.invoice,
        )

    def test_beslisregel_is_waar_met_geldige_machtiging(self) -> None:
        self.assertTrue(invoice_will_be_debited(self.invoice))

    def test_beslisregel_is_onwaar_als_de_poort_dicht_is(self) -> None:
        """Misbruikscenario: mail en afschrijving mogen nooit uiteenlopen."""
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        self.assertFalse(invoice_will_be_debited(self.invoice))

    def test_beslisregel_is_onwaar_bij_een_ingetrokken_machtiging(self) -> None:
        self.mandate.status = DirectDebitMandate.STATUS_REVOKED
        self.mandate.save(update_fields=["status"])
        self.assertFalse(invoice_will_be_debited(self.invoice))

    def test_beslisregel_is_onwaar_boven_de_grens(self) -> None:
        self.invoice.total_incl_vat = Decimal("1200.00")
        self.invoice.save(update_fields=["total_incl_vat"])
        self.assertFalse(invoice_will_be_debited(self.invoice))

    def test_mail_toont_de_afschrijf_regel_en_geen_knop(self) -> None:
        from django.template.loader import render_to_string

        from orders.services.invoice_email import _build_invoice_email_context

        ctx = _build_invoice_email_context(self.invoice, None)
        ctx["direct_debit_notice"] = True
        html = render_to_string("emails/invoice_email.html", ctx)

        self.assertIn("automatisch van je rekening afgeschreven", html)
        self.assertNotIn("Betaal direct", html)
        self.assertNotIn(self.tenant.iban, html)

    def test_mail_zonder_machtiging_houdt_de_knop(self) -> None:
        from django.template.loader import render_to_string

        from orders.services.invoice_email import _build_invoice_email_context

        ctx = _build_invoice_email_context(self.invoice, "https://mollie.test/pay")
        ctx["direct_debit_notice"] = False
        html = render_to_string("emails/invoice_email.html", ctx)

        self.assertIn("Betaal direct", html)
        self.assertNotIn("automatisch van je rekening afgeschreven", html)

    def test_er_wordt_geen_betaallink_gemaakt(self) -> None:
        from orders.services.invoice_email import enqueue_invoice_email

        with (
            patch(_LINK) as mock_link,
            patch("notifications.email_queue.enqueue.enqueue"),
            patch("orders.services.invoice_email._ensure_pdf"),
        ):
            enqueue_invoice_email(self.invoice)

        mock_link.assert_not_called()

    def test_zonder_machtiging_wordt_de_betaallink_wel_gemaakt(self) -> None:
        from orders.services.invoice_email import enqueue_invoice_email

        self.mandate.delete()
        with (
            patch(_LINK) as mock_link,
            patch("notifications.email_queue.enqueue.enqueue"),
            patch("orders.services.invoice_email._ensure_pdf"),
        ):
            enqueue_invoice_email(self.invoice)

        mock_link.assert_called_once()
