"""Alleen gecontroleerd mailboxbewijs kan een nieuwsbriefkeuze bevestigen."""

from __future__ import annotations

from datetime import timedelta
from typing import TypedDict
from unittest.mock import patch

from django.core import signing
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from customers.services.newsletter_consent import (
    MAILBOX_PROOF_MAX_AGE,
    MAILBOX_PROOF_SALT,
    MailboxContext,
    NewsletterConsentError,
    confirm_newsletter,
    request_newsletter,
    unsubscribe_newsletter,
)
from gifts.models import GiftCampaign, GiftGrant
from products.models import Product


class ConsentCopy(TypedDict):
    source: str
    text_version: str


class NewsletterConsentTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        clock_patcher = patch(
            "django.core.signing.time.time", return_value=timezone.now().timestamp()
        )
        self.clock = clock_patcher.start()
        self.addCleanup(clock_patcher.stop)
        self.email = "lezer@example.com"
        self.options: ConsentCopy = {
            "source": "korenschoof_signup",
            "text_version": "korenschoof-v1",
        }

    def context(self, action: str = "confirm", *, tenant_id: int | None = None) -> MailboxContext:
        # Echte ondertekende fixture, geen mock van de verifier of toekomstige mailflow.
        return MailboxContext(
            signing.dumps(
                {
                    "scope": f"newsletter-{action}",
                    "tenant": tenant_id or self.tenant.pk,
                    "email": self.email,
                },
                salt=f"{MAILBOX_PROOF_SALT}.{action}",
            )
        )

    def test_pending_request_is_idempotent_and_never_confirms(self) -> None:
        first = request_newsletter(self.tenant, self.email, **self.options)
        second = request_newsletter(self.tenant, " LEZER@EXAMPLE.COM ", **self.options)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.status, NewsletterConsent.Status.PENDING)
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(
            ActivityLog.objects.filter(
                tenant=self.tenant, target_type="newsletter_consent"
            ).count(),
            1,
        )

    def test_confirm_requires_real_proof_and_is_idempotent_without_customer(self) -> None:
        context = self.context()
        first = confirm_newsletter(self.tenant, context, **self.options)
        second = confirm_newsletter(self.tenant, context, **self.options)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.status, NewsletterConsent.Status.CONFIRMED)
        self.assertIsNotNone(second.confirmed_at)
        self.assertIsNone(second.customer_id)
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 1)

    def test_unverified_email_boolean_tampered_and_wrong_scope_fail(self) -> None:
        for context in (
            self.email,
            True,
            None,
            MailboxContext(self.context().proof + "tampered"),
            self.context("unsubscribe"),
            self.context(tenant_id=self.other_tenant.pk),
        ):
            with (
                self.subTest(context_type=type(context).__name__),
                self.assertRaises(NewsletterConsentError),
            ):
                confirm_newsletter(self.tenant, context, **self.options)  # type: ignore[arg-type]
        self.assertFalse(NewsletterConsent.objects.filter(tenant=self.tenant).exists())

    def test_expired_or_malformed_signed_proof_fails_without_writes(self) -> None:
        context = self.context()
        self.clock.return_value += MAILBOX_PROOF_MAX_AGE + 1
        with self.assertRaises(NewsletterConsentError):
            confirm_newsletter(self.tenant, context, **self.options)
        payloads: tuple[object, ...] = (
            [],
            {"scope": "newsletter-confirm", "tenant": self.tenant.pk, "email": True},
        )
        for payload in payloads:
            malformed = MailboxContext(signing.dumps(payload, salt=f"{MAILBOX_PROOF_SALT}.confirm"))
            with self.assertRaises(NewsletterConsentError):
                confirm_newsletter(self.tenant, malformed, **self.options)

    def test_request_does_not_clear_suppression_and_reconfirmation_is_explicit(self) -> None:
        consent = confirm_newsletter(self.tenant, self.context(), **self.options)
        unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="reader")
        pending = request_newsletter(self.tenant, self.email, **self.options)
        self.assertEqual(pending.status, NewsletterConsent.Status.UNSUBSCRIBED)
        with self.assertRaises(NewsletterConsentError):
            confirm_newsletter(self.tenant, self.context(), **self.options)
        confirmed = confirm_newsletter(
            self.tenant, self.context(), explicit_resubscribe=True, **self.options
        )
        self.assertEqual(confirmed.pk, consent.pk)
        self.assertEqual(confirmed.status, NewsletterConsent.Status.CONFIRMED)
        self.assertEqual(
            list(
                NewsletterConsentEvent.objects.filter(tenant=self.tenant)
                .order_by("pk")
                .values_list("status", flat=True)
            ),
            ["confirmed", "unsubscribed", "confirmed"],
        )

    def test_unsubscribe_without_prior_signup_is_idempotent_and_tenant_scoped(self) -> None:
        request_newsletter(self.other_tenant, self.email, **self.options)
        first = unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="provider")
        second = unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="provider")
        self.assertEqual(first.pk, second.pk)
        self.assertIsNone(first.customer_id)
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(
            NewsletterConsent.objects.get(tenant=self.other_tenant, email=self.email).status,
            "pending",
        )
        with self.assertRaises(NewsletterConsentError):
            unsubscribe_newsletter(self.tenant, self.context(), source="reader")

    def test_missing_consent_text_or_source_fails_even_with_proof(self) -> None:
        invalid_copies: tuple[ConsentCopy, ...] = (
            {"source": "", "text_version": "v1"},
            {"source": "signup", "text_version": " "},
        )
        for options in invalid_copies:
            with self.subTest(options=options), self.assertRaises(NewsletterConsentError):
                confirm_newsletter(self.tenant, self.context(), **options)

    def test_audit_contains_ids_but_not_mailbox_or_proof(self) -> None:
        context = self.context()
        confirm_newsletter(self.tenant, context, **self.options)
        event = ActivityLog.objects.get(tenant=self.tenant, target_type="newsletter_consent")
        self.assertIsNotNone(event.target_id)
        self.assertNotIn(self.email, str(event.changes) + event.target_label)
        self.assertNotIn(context.proof, repr(context) + str(event.changes))

    def test_failure_writing_history_rolls_back_status(self) -> None:
        consent = request_newsletter(self.tenant, self.email, **self.options)
        with patch.object(
            NewsletterConsentEvent, "save", side_effect=RuntimeError("history unavailable")
        ):
            with self.assertRaises(RuntimeError):
                confirm_newsletter(self.tenant, self.context(), **self.options)
        consent.refresh_from_db()
        self.assertEqual(consent.status, NewsletterConsent.Status.PENDING)

    def test_unsubscribe_logs_customer_optout_even_when_already_unsubscribed(self) -> None:
        unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="reader")
        self.customer.email = self.email
        self.customer.monthly_update_enabled = True
        self.customer.save(update_fields=["email", "monthly_update_enabled"])

        unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="reader")

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.monthly_update_enabled)
        log = ActivityLog.objects.get(tenant=self.tenant, action="newsletter_customer_optout")
        self.assertEqual(log.changes["customers"], 1)

    def test_unsubscribe_without_customer_change_adds_no_optout_log(self) -> None:
        unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="reader")

        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="newsletter_customer_optout"
            ).exists()
        )

    def test_unsubscribe_preserves_gift_and_unrelated_customer_preferences(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="test",
            name="Cadeau",
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        grant = GiftGrant.objects.create(
            tenant=self.tenant,
            campaign=campaign,
            product=product,
            email=self.email,
            issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=90),
        )
        expiry = grant.expires_at
        unsubscribe_newsletter(self.tenant, self.context("unsubscribe"), source="reader")
        grant.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual(grant.expires_at, expiry)
        self.assertIsNone(grant.order_id)
        self.assertTrue(self.customer.baking_reminder_enabled)
        self.assertTrue(self.customer.review_request_enabled)
