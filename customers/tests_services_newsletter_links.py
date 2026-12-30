from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.core import signing
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from customers.services.newsletter_links import (
    InvalidNewsletterLink,
    load_unsubscribe_email,
    load_unsubscribe_token,
    make_gift_unsubscribe_url,
    make_mailbox_unsubscribe_url,
    make_unsubscribe_url,
    resubscribe_from_token,
    unsubscribe_from_token,
)
from gifts.models import GiftCampaign
from gifts.services.issuance import issue_signup_gift
from products.models import Product


class NewsletterLinkTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="reader@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )

    def test_reader_without_customer_has_scoped_readonly_link_and_idempotent_unsubscribe(
        self,
    ) -> None:
        url = make_unsubscribe_url(self.tenant, self.consent.pk)
        token = url.rstrip("/").rsplit("/", 1)[-1]
        self.assertEqual(load_unsubscribe_token(self.tenant, token), self.consent)
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 0)
        for _ in range(2):
            unsubscribe_from_token(self.tenant, token, requested=True)
        self.consent.refresh_from_db()
        self.assertEqual(self.consent.status, "unsubscribed")
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 1)

    def test_wrong_tenant_scope_age_or_missing_intent_is_closed(self) -> None:
        token = make_unsubscribe_url(self.tenant, self.consent.pk).rstrip("/").rsplit("/", 1)[-1]
        for tenant, value in (
            (self.other_tenant, token),
            (self.tenant, signing.dumps({"scope": "wrong"})),
        ):
            with self.assertRaises(InvalidNewsletterLink):
                load_unsubscribe_token(tenant, value)
        with patch("django.core.signing.time.time", return_value=10**11):
            with self.assertRaises(InvalidNewsletterLink):
                load_unsubscribe_token(self.tenant, token)
        with self.assertRaises(InvalidNewsletterLink):
            unsubscribe_from_token(self.tenant, token, requested=False)
        self.consent.refresh_from_db()
        self.assertEqual(self.consent.status, "confirmed")

    def test_invitation_optout_does_not_require_newsletter_consent_or_consume_gift(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            name="Gift",
            slug="gift",
            is_active=True,
            issuance_limit=5,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=1),
        )
        grant, _ = issue_signup_gift(self.tenant, campaign.pk, "friend@example.com")
        token = make_gift_unsubscribe_url(self.tenant, grant.pk).rstrip("/").rsplit("/", 1)[-1]
        self.assertFalse(
            NewsletterConsent.objects.filter(tenant=self.tenant, email=grant.email).exists()
        )
        unsubscribe_from_token(self.tenant, token, requested=True)
        grant.refresh_from_db()
        self.assertIsNone(grant.order_id)
        self.assertTrue(grant.code)
        self.assertEqual(
            NewsletterConsent.objects.get(tenant=self.tenant, email=grant.email).status,
            "unsubscribed",
        )


class MailboxUnsubscribeTokenTests(FrozenTimeMixin, TwoTenantTestCase):
    """Afmelden per adres, ook zonder consent-record; docs/features/afmelden-een-klik.md."""

    SCHEDULE = "notifications.services.broadcast_suppression.schedule_broadcast_suppression"

    def token(self, email: str = " Oud@Example.com ") -> str:
        return make_mailbox_unsubscribe_url(self.tenant, email).rstrip("/").rsplit("/", 1)[-1]

    def test_reader_without_consent_is_unsubscribed_and_suppressed_after_commit(self) -> None:
        token = self.token()
        self.assertEqual(load_unsubscribe_email(self.tenant, token), "oud@example.com")
        with patch(self.SCHEDULE) as schedule:
            for _ in range(2):
                unsubscribe_from_token(self.tenant, token, requested=True)
        consent = NewsletterConsent.objects.get(tenant=self.tenant, email="oud@example.com")
        self.assertEqual(consent.status, "unsubscribed")
        self.assertEqual(consent.source, "newsletter-link")
        self.assertEqual(NewsletterConsentEvent.objects.filter(consent=consent).count(), 1)
        schedule.assert_called_with(self.tenant, "oud@example.com", suppress=True)

    def test_mailbox_token_is_scoped_to_tenant_and_valid_address(self) -> None:
        token = self.token()
        with self.assertRaises(InvalidNewsletterLink):
            load_unsubscribe_email(self.other_tenant, token)
        with self.assertRaises(InvalidNewsletterLink):
            make_mailbox_unsubscribe_url(self.tenant, "geen-adres")
        forged = signing.dumps(
            {"scope": "newsletter-mailbox-unsubscribe", "tenant": self.tenant.pk, "email": "x"},
            salt="newsletter-unsubscribe-v1",
        )
        with self.assertRaises(InvalidNewsletterLink):
            load_unsubscribe_email(self.tenant, forged)
        with self.assertRaises(InvalidNewsletterLink):
            load_unsubscribe_email(self.tenant, signing.dumps({"scope": "x"}))

    def test_old_consent_token_still_resolves_to_its_address(self) -> None:
        consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="reader@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        token = make_unsubscribe_url(self.tenant, consent.pk).rstrip("/").rsplit("/", 1)[-1]
        self.assertEqual(load_unsubscribe_email(self.tenant, token), "reader@example.com")

    def test_resubscribe_only_after_unsubscribe_and_removes_suppression(self) -> None:
        token = self.token()
        with patch(self.SCHEDULE):
            with self.assertRaises(InvalidNewsletterLink):
                resubscribe_from_token(self.tenant, token, requested=True)
            self.assertFalse(NewsletterConsent.objects.filter(tenant=self.tenant).exists())
            unsubscribe_from_token(self.tenant, token, requested=True)
        with patch(self.SCHEDULE) as schedule:
            with self.assertRaises(InvalidNewsletterLink):
                resubscribe_from_token(self.tenant, token, requested=False)
            for _ in range(2):
                consent = resubscribe_from_token(self.tenant, token, requested=True)
        self.assertEqual(consent.status, "confirmed")
        self.assertEqual(consent.source, "newsletter-link-resubscribe")
        schedule.assert_called_once_with(self.tenant, "oud@example.com", suppress=False)
        self.assertEqual(NewsletterConsentEvent.objects.filter(consent=consent).count(), 2)
