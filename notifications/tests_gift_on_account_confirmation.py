"""Spec 33: een cadeauorder met betaalde extra's op rekening.

De betaalroute kiest de bestaande bevestiging op rekening (nooit ook de gewone).
Die toont de cadeauregel als gratis, het betaalde deel op rekening, de
afhaalgegevens, en geen doorgeefblok (besluit sep 2026: doorgeven is een aparte
mail na het ophalen). Zo'n order telt voor die doorgeefmail net als elke andere
cadeauorder. Een gewone bestelling op rekening houdt haar bevestiging. Alle mail
is lokale capture.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.services import send_order_confirmation_on_account
from branding.models import BrandKit
from gifts.services.forward_mail import forward_candidates
from gifts.tests_services_order_mail_context import gift_routes
from notifications.email_queue._renderers import render_order_confirmation_on_account
from orders.models import Order
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_status import OrderStatusService
from orders.tests_services_gift_checkout import GiftCheckoutBase

KEY = "33333333-3333-4333-8333-333333333333"
SHARE_BLOCK = ("Een klein gebaar kan verder rijzen", "Geef een broodje door", "/cadeau/doorgeven/")


class GiftOnAccountBase(GiftCheckoutBase):
    """Cadeau plus twee betaalde krentenbollen, betaalwijze op rekening."""

    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.cutoff_time, self.tenant.order_cutoff_days = time(20, 0), 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.customer.email = "sam@example.com"
        self.customer.save(update_fields=["email"])
        self.order, _token = self._create(
            [OrderLineInput(product_id=self.extra.pk, quantity=2)],
            payment_method="on_account",
            idempotency_key=KEY,
        )

    def render(self, order: Order | None = None) -> tuple[str, str, str]:
        target = order or self.order
        subject, html, plain, _from = render_order_confirmation_on_account(
            self.tenant.pk, {"order_id": target.pk}
        )
        return subject, html, plain

    def plain_on_account_order(self) -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.extra.pk, quantity=2)],
            fulfilment_type="pickup",
            payment_method="on_account",
            tenant=self.tenant,
            pickup_date=self.pickup_date,
            pickup_location=self.location,
        )
        return order


class GiftOnAccountConfirmationTests(GiftOnAccountBase):
    def test_gift_line_is_free_and_paid_part_is_on_account(self) -> None:
        self.assertEqual(self.order.payment_method, "on_account")
        self.assertEqual(self.order.total, Decimal("2.18"))
        subject, html, plain = self.render()
        self.assertEqual(subject, "Je cadeaubroodje is besteld")
        for body in (html, plain):
            self.assertIn("Je cadeaubroodje is besteld", body)
            self.assertIn("Broodje als cadeautje", body)
            self.assertIn("(cadeau)", body)
            self.assertIn("Krentenbol", body)
            self.assertIn("2,18", body)
            self.assertIn("Op rekening", body)
            self.assertIn("rest van je bestelling verloopt op rekening", body)
            self.assertIn(self.location.name, body)
            self.assertIn(self.order.order_number, body)
            self.assertIn("Ander ophaalmoment?", body)
            self.assertNotIn("Bestelling wijzigen?", body)
            self.assertNotIn(self.grant.code, body)
            for gone in SHARE_BLOCK:
                self.assertNotIn(gone, body)
            for wrong in ("Niets te betalen", "Voldaan via", "Betaal nu"):
                self.assertNotIn(wrong, body)

    def test_only_the_gift_line_is_marked_as_gift(self) -> None:
        _subject, html, _plain = self.render()
        self.assertEqual(html.count("(cadeau)"), 1)

    def test_direct_on_account_send_uses_the_same_gift_context(self) -> None:
        self.assertTrue(send_order_confirmation_on_account(self.order))
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        html = str(message.alternatives[0][0])  # type: ignore[union-attr]
        self.assertEqual(message.subject, "Je cadeaubroodje is besteld")
        self.assertIn("(cadeau)", html)
        self.assertNotIn("Geef een broodje door", html)

    def test_gift_context_costs_one_query(self) -> None:
        with CaptureQueriesContext(connection) as queries:
            self.render()
        grant_queries = [q for q in queries if "gifts_giftgrant" in q["sql"]]
        self.assertEqual(len(grant_queries), 1)

    @patch("orders.services._order_status_email.enqueue")
    @patch("orders.services._order_confirmation_email.enqueue")
    def test_processing_enqueues_only_the_on_account_confirmation(
        self, enqueue: MagicMock, _bakery: MagicMock
    ) -> None:
        Order.objects.filter(pk=self.order.pk).update(confirmation_email_sent_at=None)
        order = Order.objects.select_related("tenant", "customer").get(pk=self.order.pk)
        with self.captureOnCommitCallbacks(execute=True):
            OrderStatusService()._send_processing_emails(order)
            OrderStatusService()._send_processing_emails(order)
        mail_types = [call.kwargs["mail_type"] for call in enqueue.call_args_list]
        self.assertEqual(mail_types, ["order_confirmation_on_account"])


class PlainOnAccountConfirmationTests(GiftOnAccountBase):
    def test_plain_on_account_order_keeps_its_confirmation(self) -> None:
        plain = self.plain_on_account_order()
        subject, html, plain_text = self.render(plain)
        self.assertEqual(subject, f"Je bestelling is gelukt, {plain.customer.name.split()[0]}!")
        for body in (html, plain_text):
            self.assertIn("Bedankt voor je bestelling", body)
            self.assertIn("De betaling verloopt op rekening.", body)
            self.assertIn("Bestelling wijzigen?", body)
            self.assertNotIn("(cadeau)", body)
            self.assertNotIn("cadeaubroodje", body)


class GiftOnAccountForwardTests(GiftOnAccountBase):
    def test_on_account_gift_order_is_a_forward_candidate(self) -> None:
        routes = gift_routes(self.tenant.pk, self.grant.campaign_id, "transactional")
        with self.settings(GIFT_REFERRAL_ROUTES=routes, GIFT_SHARE_BLOCK_ROUTES=routes):
            Order.objects.filter(pk=self.order.pk).update(
                status="completed", pickup_date=timezone.localdate() - timedelta(days=2)
            )
            candidates = list(forward_candidates(self.tenant, timezone.localdate()))
        self.assertEqual([grant.pk for grant in candidates], [self.grant.pk])
        self.assertEqual(candidates[0].order_id, self.order.pk)
        self.assertEqual(self.order.payment_method, "on_account")
