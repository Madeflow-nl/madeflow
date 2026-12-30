"""Integratie-tests: de Mailgun-webhook plant/lost een bounce-retry op (COMMIT_5).

Gaat door de échte HTTP-keten (``mailgun_webhook_view`` -> ``create_bounce_alert``
-> ``handle_bounce_for_retry`` en de ``delivered`` -> ``resolve_bounce_retry``),
zodat de bedrading zelf getest is, niet alleen de service. Hergebruikt de
payload-/signature-helpers uit ``test_mailgun_webhook``.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from notifications.models import BounceRetry, EmailDeliveryLog
from notifications.tests.test_mailgun_webhook import (
    SIGNING_KEY,
    WEBHOOK_URL,
    _make_payload,
)

RBL_MESSAGE = "your IP 1.2.3.4 is in RBL ... spamcop ..."
RECIPIENT = "klant@example.com"


@override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
@patch("notifications.services.send_email", return_value=True)
class BounceRetryWebhookTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()

    def _post(self, **kwargs: Any) -> int:
        payload = _make_payload(tenant_id=str(self.tenant.pk), **kwargs)
        resp = self.anon.post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        return resp.status_code

    def _make_account(self, email: str) -> CustomerAccount:
        user = User.objects.create_user(username=f"u-{email}", email=email, password="x")
        self.customer.email = "iets-anders@x.nl"
        self.customer.save(update_fields=["email"])
        return CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )

    def test_rbl_order_confirmation_schedules_ledger(self, _send: MagicMock) -> None:
        self.assertEqual(
            self._post(
                event="failed",
                severity="permanent",
                event_id="rbl-conf-1",
                email_type="order_confirmation",
                order_id="42",
                error_code="550",
                error_message=RBL_MESSAGE,
            ),
            200,
        )
        row = BounceRetry.objects.get()
        self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
        self.assertEqual(row.context_ids, {"order_id": 42})
        self.assertEqual(row.mail_type, "order_confirmation")

    def test_rbl_order_reminder_resolves_account(self, _send: MagicMock) -> None:
        account = self._make_account(RECIPIENT)
        self.assertEqual(
            self._post(
                event="failed",
                severity="permanent",
                event_id="rbl-rem-1",
                email_type="order_reminder",
                recipient=RECIPIENT,
                error_code="550",
                error_message=RBL_MESSAGE,
            ),
            200,
        )
        row = BounceRetry.objects.get()
        self.assertEqual(row.context_ids, {"account_id": account.pk})

    def test_address_invalid_does_not_schedule(self, _send: MagicMock) -> None:
        # Echte adres-ongeldig-bounce -> nooit retrien (alleen de bestaande alert).
        self.assertEqual(
            self._post(
                event="failed",
                severity="permanent",
                event_id="addr-1",
                email_type="order_confirmation",
                order_id="42",
                error_code="550",
                error_message="mailbox does not exist; no such user",
            ),
            200,
        )
        self.assertEqual(BounceRetry.objects.count(), 0)

    def test_reminder_without_account_does_not_schedule(self, _send: MagicMock) -> None:
        # Geen matchend account -> fail-closed, geen rij.
        self.assertEqual(
            self._post(
                event="failed",
                severity="permanent",
                event_id="rbl-rem-noacc",
                email_type="order_reminder",
                recipient="onbekend@example.com",
                error_code="550",
                error_message=RBL_MESSAGE,
            ),
            200,
        )
        self.assertEqual(BounceRetry.objects.count(), 0)

    def test_delivered_resolves_scheduled_retry(self, _send: MagicMock) -> None:
        self._post(
            event="failed",
            severity="permanent",
            event_id="rbl-conf-2",
            email_type="order_confirmation",
            order_id="42",
            error_code="550",
            error_message=RBL_MESSAGE,
        )
        self.assertEqual(BounceRetry.objects.get().status, BounceRetry.Status.SCHEDULED)

        # Latere geslaagde bezorging van dezelfde mail lost de retry op.
        self.assertEqual(
            self._post(
                event="delivered",
                event_id="deliv-1",
                email_type="order_confirmation",
                order_id="42",
            ),
            200,
        )
        row = BounceRetry.objects.get()
        self.assertEqual(row.status, BounceRetry.Status.RESOLVED)
        self.assertIsNone(row.next_attempt_at)

    def test_delivered_for_other_order_leaves_retry(self, _send: MagicMock) -> None:
        self._post(
            event="failed",
            severity="permanent",
            event_id="rbl-conf-3",
            email_type="order_confirmation",
            order_id="42",
            error_code="550",
            error_message=RBL_MESSAGE,
        )
        # Delivered van een ándere order raakt deze retry niet.
        self._post(
            event="delivered",
            event_id="deliv-2",
            email_type="order_confirmation",
            order_id="99",
        )
        self.assertEqual(BounceRetry.objects.get().status, BounceRetry.Status.SCHEDULED)
        # Sanity: de delivered-log is wel aangemaakt.
        self.assertTrue(EmailDeliveryLog.objects.filter(mailgun_event_id="deliv-2").exists())
