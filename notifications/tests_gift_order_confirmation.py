"""Spec 32: de gewone bestelbevestiging van een cadeauorder.

Eén bevestiging, afhaalgegevens blijven, EUR 0 zonder betaaltekst of betaalknop,
geen account- of herhaalpromotie. Het doorgeefblok staat er sinds sep 2026 niet
meer in: doorgeven is een aparte mail na het ophalen. Alle mail is lokale capture.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core import mail

from branding.models import BrandKit
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from notifications.email_queue._renderers import render_order_confirmation
from notifications.services import send_order_confirmation
from orders.services.order_creation_flow import settle_zero_amount_order


class GiftOrderConfirmationTests(GiftOrderMailBase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.customer.email = "sam@example.com"
        self.customer.save(update_fields=["email"])

    def render(self) -> tuple[str, str, str]:
        subject, html, plain, _from = render_order_confirmation(
            self.tenant.pk, {"order_id": self.order.pk}
        )
        return subject, html, plain

    def test_zero_order_mail_has_pickup_and_gift_without_share_block(self) -> None:
        subject, html, plain = self.render()
        self.assertEqual(subject, "Je cadeaubroodje is besteld")
        for body in (html, plain):
            self.assertIn("Je cadeaubroodje is besteld", body)
            self.assertIn(self.location.name, body)
            self.assertIn("Broodje als cadeautje", body)
            self.assertIn("(cadeau)", body)
            self.assertIn("Niets te betalen", body)
            self.assertNotIn(self.grant.code, body)
            for gone in ("Een klein gebaar kan verder rijzen", "Geef een broodje door"):
                self.assertNotIn(gone, body)
            self.assertNotIn("/cadeau/doorgeven/", body)
            # De algemene FAQ mag "bij afhalen" noemen; deze order mag geen
            # instructie krijgen om bij afhalen te betalen.
            for wrong in ("Voldaan via", "Betaal nu", "Nog te voldoen", "Je betaalt bij afhalen"):
                self.assertNotIn(wrong, body)
            self.assertNotIn("Nooit meer vergeten te bestellen", body)
            self.assertNotIn("Maak een account aan", body)
            self.assertNotIn("Wijzig producten", body)

    def test_direct_resend_has_no_block(self) -> None:
        self.assertTrue(send_order_confirmation(self.order))
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        html = str(message.alternatives[0][0])  # type: ignore[union-attr]
        self.assertEqual(message.subject, "Je cadeaubroodje is besteld")
        self.assertIn("Niets te betalen", html)
        self.assertNotIn("Geef een broodje door", html)

    @patch("orders.services._order_status_email.enqueue")
    @patch("orders.services._order_confirmation_email.enqueue")
    def test_zero_settle_enqueues_exactly_one_confirmation(
        self, enqueue: MagicMock, _bakery: MagicMock
    ) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            settle_zero_amount_order(self.order)
            settle_zero_amount_order(self.order)
        mail_types = [call.kwargs["mail_type"] for call in enqueue.call_args_list]
        self.assertEqual(mail_types, ["order_confirmation"])
        self.assertEqual(
            enqueue.call_args.kwargs["idempotency_key"], f"order-confirmation:{self.order.pk}"
        )
