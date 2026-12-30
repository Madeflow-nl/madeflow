"""Nieuwsbriefbewijs is tenantgebonden en onafhankelijk van een klantaccount."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent


class NewsletterConsentModelTests(FrozenTimeMixin, TwoTenantTestCase):
    def consent(self) -> NewsletterConsent:
        return NewsletterConsent(
            tenant=self.tenant,
            email="lezer@example.com",
            source="korenschoof_signup",
            text_version="korenschoof-v1",
            requested_at=timezone.now(),
        )

    def test_old_default_true_is_not_converted_to_consent(self) -> None:
        self.assertTrue(self.customer.monthly_update_enabled)
        self.assertFalse(NewsletterConsent.objects.filter(tenant=self.tenant).exists())
        consent = self.consent()
        consent.save()
        self.assertEqual(consent.status, NewsletterConsent.Status.PENDING)
        self.assertIsNone(consent.confirmed_at)
        self.assertIsNone(consent.customer_id)

    def test_normalized_mailbox_is_unique_per_tenant(self) -> None:
        consent = self.consent()
        consent.email = " Lezer@Example.COM "
        consent.save()
        self.assertEqual(consent.email, "lezer@example.com")
        with self.assertRaises(ValidationError):
            self.consent().save()
        other = self.consent()
        other.tenant = self.other_tenant
        other.save()
        self.assertEqual(NewsletterConsent.objects.filter(tenant=self.other_tenant).count(), 1)

    def test_customer_from_another_tenant_is_rejected(self) -> None:
        consent = self.consent()
        consent.customer = self.other_customer
        with self.assertRaises(ValidationError):
            consent.save()

    def test_confirmed_requires_time_source_and_text_version(self) -> None:
        for field in ("confirmed_at", "source", "text_version"):
            with self.subTest(field=field):
                consent = self.consent()
                consent.status = NewsletterConsent.Status.CONFIRMED
                consent.confirmed_at = timezone.now()
                setattr(consent, field, None if field == "confirmed_at" else "")
                with self.assertRaises(ValidationError):
                    consent.save()

    def test_database_rejects_unproven_confirmed_state_and_duplicate_mailbox(self) -> None:
        consent = self.consent()
        consent.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            NewsletterConsent.objects.filter(tenant=self.tenant, pk=consent.pk).update(
                status=NewsletterConsent.Status.CONFIRMED
            )
        other = self.consent()
        other.email = "ander@example.com"
        other.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            NewsletterConsent.objects.filter(tenant=self.tenant, pk=other.pk).update(
                email="LEZER@example.com"
            )

    def test_history_survives_unsubscribe_and_cannot_be_overwritten(self) -> None:
        consent = self.consent()
        consent.status = NewsletterConsent.Status.CONFIRMED
        consent.confirmed_at = timezone.now()
        consent.save()
        event = NewsletterConsentEvent.objects.create(
            tenant=self.tenant,
            consent=consent,
            status=consent.status,
            source=consent.source,
            text_version=consent.text_version,
        )
        consent.status = NewsletterConsent.Status.UNSUBSCRIBED
        consent.unsubscribed_at = timezone.now()
        consent.save()
        event.refresh_from_db()
        self.assertEqual(event.status, NewsletterConsent.Status.CONFIRMED)
        event.status = NewsletterConsent.Status.UNSUBSCRIBED
        with self.assertRaises(ValidationError):
            event.save()

    def test_event_cannot_point_to_consent_in_another_tenant(self) -> None:
        consent = self.consent()
        consent.save()
        event = NewsletterConsentEvent(
            tenant=self.other_tenant,
            consent=consent,
            status=consent.status,
            source=consent.source,
            text_version=consent.text_version,
        )
        with self.assertRaises(ValidationError):
            event.save()
