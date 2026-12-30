from __future__ import annotations

import base64
import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.test import Client, override_settings
from django.utils import timezone

from accounts.services.email_preferences import unsubscribe
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from customers.services.newsletter_consent import (
    MAILBOX_PROOF_SALT,
    MailboxContext,
    confirm_newsletter,
)
from notifications.models import BroadcastDelivery
from notifications.services.broadcast import record_broadcast_delivery
from notifications.services.newsletter_unsubscribe import apply_provider_unsubscribe

SECRET = "test-only:newsletter-hook"


@override_settings(ANYMAIL={"WEBHOOK_SECRET": SECRET})
class ProviderUnsubscribeTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email=self.customer.email.lower(),
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        self.other = NewsletterConsent.objects.create(
            tenant=self.other_tenant,
            email=self.consent.email,
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        msg = EmailMultiAlternatives(to=[self.consent.email])
        msg.metadata = {"message_stream": "newsletter", "postmark_server_id": "123"}  # type: ignore[attr-defined]
        msg.anymail_status = SimpleNamespace(message_id="known-message")  # type: ignore[attr-defined]
        record_broadcast_delivery(msg, self.tenant)
        self.payload = {
            "RecordType": "SubscriptionChange",
            "ChangedAt": timezone.now().isoformat(),
            "MessageID": "known-message",
            "ServerID": 123,
            "MessageStream": "newsletter",
            "Recipient": self.consent.email,
            "SuppressSending": True,
            "SuppressionReason": "ManualSuppression",
            "Origin": "Recipient",
            "Metadata": {"tenant_id": str(self.tenant.pk)},
        }

    def test_real_authenticated_webhook_is_idempotent_and_preserves_other_tenant(self) -> None:
        browser = Client()
        auth = "Basic " + base64.b64encode(SECRET.encode()).decode()
        for _ in range(2):
            response = browser.post(
                "/notifications/webhooks/postmark/",
                json.dumps(self.payload),
                content_type="application/json",
                HTTP_AUTHORIZATION=auth,
            )
            self.assertEqual(response.status_code, 200)
        self.consent.refresh_from_db()
        self.other.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual(self.consent.status, "unsubscribed")
        self.assertEqual(self.other.status, "confirmed")
        self.assertFalse(self.customer.monthly_update_enabled)
        self.assertTrue(self.customer.baking_reminder_enabled)
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(BroadcastDelivery.objects.filter(tenant=self.tenant).count(), 1)

    def test_unknown_binding_and_provider_reactivation_cannot_change_consent(self) -> None:
        variants: list[dict[str, Any]] = [
            {"MessageID": "unknown"},
            {"ServerID": 999},
            {"MessageStream": "outbound"},
            {"Recipient": "else@example.com"},
            {"SuppressSending": False},
            {"Metadata": {"tenant_id": str(self.other_tenant.pk)}},
            {"MessageID": None},
        ]
        for change in variants:
            raw = {**self.payload, **change}
            event = SimpleNamespace(esp_event=raw, metadata=raw["Metadata"])
            self.assertFalse(apply_provider_unsubscribe(event, provider="Postmark"))
        self.assertFalse(
            apply_provider_unsubscribe(
                SimpleNamespace(esp_event=self.payload, metadata=self.payload["Metadata"]),
                provider="Mailgun",
            )
        )
        response = Client().post(
            "/notifications/webhooks/postmark/",
            json.dumps(self.payload),
            content_type="application/json",
        )
        self.assertIn(response.status_code, (400, 401, 403))
        self.consent.refresh_from_db()
        self.assertEqual(self.consent.status, "confirmed")

    def test_existing_customer_link_updates_the_same_consent(self) -> None:
        unsubscribe(self.customer, "maandbericht")
        self.consent.refresh_from_db()
        self.assertEqual(self.consent.status, "unsubscribed")

    def test_delayed_provider_retry_cannot_undo_later_explicit_resubscription(self) -> None:
        event = SimpleNamespace(esp_event=self.payload, metadata=self.payload["Metadata"])
        self.assertTrue(apply_provider_unsubscribe(event, provider="Postmark"))
        later = timezone.now() + timedelta(hours=1)
        with patch("django.utils.timezone.now", return_value=later):
            proof = MailboxContext(
                signing.dumps(
                    {
                        "scope": "newsletter-confirm",
                        "tenant": self.tenant.pk,
                        "email": self.consent.email,
                    },
                    salt=f"{MAILBOX_PROOF_SALT}.confirm",
                )
            )
            confirm_newsletter(
                self.tenant,
                proof,
                source="explicit-test",
                text_version="v2",
                explicit_resubscribe=True,
            )
            self.assertTrue(apply_provider_unsubscribe(event, provider="Postmark"))
        self.consent.refresh_from_db()
        self.assertEqual(self.consent.status, "confirmed")
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 2)
