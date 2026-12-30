"""Service-test voor de klant-welkom enqueue-helper (C7e).

Renderer-inhoud wordt apart gedekt in
notifications/tests_order_status_renderers.py.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase


class EnqueueConsumerWelcomeTests(MadeFlowTestCase):
    """`enqueue_consumer_welcome` zet de welkom-mail na commit in de queue."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant
        )

    @patch("notifications.email_queue.enqueue.enqueue")
    def test_enqueues_with_key_and_sets_sent_at(self, mock_enqueue: MagicMock) -> None:
        from accounts.services import enqueue_consumer_welcome

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_consumer_welcome(self.account)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "consumer_welcome")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"account_id": self.account.id})
        self.assertEqual(kwargs["idempotency_key"], f"welcome-consumer:{self.account.id}")
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.consumer_welcome_sent_at)

    @patch("notifications.email_queue.enqueue.enqueue")
    def test_idempotent_skips_when_already_sent(self, mock_enqueue: MagicMock) -> None:
        from accounts.services import enqueue_consumer_welcome

        self.account.consumer_welcome_sent_at = timezone.now()
        self.account.save(update_fields=["consumer_welcome_sent_at"])

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_consumer_welcome(self.account)

        mock_enqueue.assert_not_called()
