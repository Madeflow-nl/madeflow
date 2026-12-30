"""Factuur- en herinneringsmail volgen de opgeslagen documenttaal (COMMIT_76)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.communication_models import CommunicationContext
from notifications.email_queue.render_language import CONTEXT_REF_KEY
from orders.models import Invoice, Order, OrderLine
from orders.services.invoice_email import enqueue_invoice_email, send_invoice_email
from orders.services.invoice_reminders import send_reminder
from orders.services.invoice_service import create_invoice_for_order
from products.models import Product

ENQUEUE = "notifications.email_queue.enqueue.enqueue"


class InvoiceMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("10.00"),
            billing_name=self.customer.name,
            billing_email="klant@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            language="fr",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        self.invoice = create_invoice_for_order(order, self.tenant)
        # Na het factureren kiest de klant Duits; de factuur blijft Frans.
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])

    def queued(self, call: Any) -> dict[str, Any]:
        with (
            patch(ENQUEUE) as enqueue,
            patch("orders.services.invoice_email.create_invoice_payment_link"),
            patch("orders.services.invoice_email._ensure_pdf"),
        ):
            call()
        return dict(enqueue.call_args.kwargs)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_queued_invoice_and_reminder_follow_the_document_language(self) -> None:
        self.assertEqual(self.invoice.language, "fr")
        factuur = self.queued(lambda: enqueue_invoice_email(self.invoice))
        herinnering = self.queued(lambda: send_reminder(self.invoice, 1))
        for kwargs in (factuur, herinnering):
            self.assertEqual(kwargs["communication_context"].language, "fr")
            self.assertEqual(kwargs["communication_context"].event_key, kwargs["idempotency_key"])
        self.assertEqual(factuur["idempotency_key"], f"invoice-send:{self.invoice.pk}")
        self.assertEqual(herinnering["idempotency_key"], f"invoice-reminder:{self.invoice.pk}:0")

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_repeated_event_reuses_one_context(self) -> None:
        first = self.queued(lambda: enqueue_invoice_email(self.invoice))
        Invoice.objects.filter(pk=self.invoice.pk).update(sent_at=None)
        second = self.queued(lambda: enqueue_invoice_email(self.invoice))
        self.assertEqual(first["communication_context"].pk, second["communication_context"].pk)
        self.assertEqual(first["idempotency_key"], second["idempotency_key"])
        self.assertEqual(CommunicationContext.objects.count(), 1)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_direct_send_renders_in_document_language_and_tracks_the_context(self) -> None:
        talen: list[str] = []

        def render(template: str, ctx: dict[str, Any]) -> str:
            talen.append(translation.get_language() or "")
            return "<p>factuur</p>"

        with (
            patch("orders.services.invoice_email.render_to_string", side_effect=render),
            patch("orders.services.invoice_email._ensure_pdf"),
            patch("orders.services.invoice_email.create_invoice_payment_link", return_value=None),
            patch("django.core.mail.EmailMultiAlternatives.send") as send,
            translation.override("de"),
        ):
            self.assertTrue(send_invoice_email(self.invoice))
            self.assertEqual(translation.get_language(), "de")
        send.assert_called_once()
        self.assertEqual(talen, ["fr", "fr"])
        context = CommunicationContext.objects.get()
        self.assertEqual(context.event_key, f"invoice-send:{self.invoice.pk}")

    def test_without_rollout_flag_mail_stays_dutch_legacy(self) -> None:
        kwargs = self.queued(lambda: send_reminder(self.invoice, 1))
        self.assertIsNone(kwargs["communication_context"])
        self.assertNotIn(CONTEXT_REF_KEY, kwargs["context_ids"])
