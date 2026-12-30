from __future__ import annotations

from django.core import mail
from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from customers.services.newsletter_audience import newsletter_audience, send_newsletter_to_reader
from notifications.context._brand import _build_brand_context
from notifications.tests_services_broadcast import routes


class NewsletterAudienceTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_only_proven_readers_enter_adapter_and_later_optout_blocks_send(self) -> None:
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="reader@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        NewsletterConsent.objects.create(tenant=self.tenant, email="pending@example.com")
        NewsletterConsent.objects.create(
            tenant=self.other_tenant,
            email="other@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        readers = list(newsletter_audience(self.tenant))
        self.assertEqual([r.email for r in readers], ["reader@example.com"])
        context = {
            **_build_brand_context(self.tenant, BrandKit.load(self.tenant)),
            "subject": "Nieuws van het erf",
        }
        with override_settings(
            NEWSLETTER_BROADCAST_ROUTES=routes(self.tenant.pk), POSTMARK_SERVER_TOKEN="test-only"
        ):
            self.assertTrue(
                send_newsletter_to_reader(
                    self.tenant, consent.pk, template_name="emails/base_email.html", context=context
                )
            )
            consent.status = "unsubscribed"
            consent.unsubscribed_at = timezone.now()
            consent.save()
            self.assertFalse(
                send_newsletter_to_reader(
                    self.tenant, consent.pk, template_name="emails/base_email.html", context=context
                )
            )
        self.assertEqual(len(mail.outbox), 1)
