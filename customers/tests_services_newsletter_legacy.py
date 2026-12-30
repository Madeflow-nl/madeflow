from __future__ import annotations

from datetime import datetime, timedelta

from django.core import mail
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from customers.services.newsletter_consent import NewsletterConsentError, confirm_legacy_pending


class ConfirmLegacyPendingTests(FrozenTimeMixin, TwoTenantTestCase):
    """Eenmalig besluit 30 sep 2026: oude pending cadeauaanvragen op de lijst."""

    def setUp(self) -> None:
        super().setUp()
        self.cutoff = timezone.now()
        earlier = self.cutoff - timedelta(days=2)
        self.old = self.consent("oud@example.com", requested_at=earlier)
        self.new = self.consent("nieuw@example.com", requested_at=self.cutoff + timedelta(hours=1))
        self.other_source = self.consent("lezer@example.com", requested_at=earlier, source="x")
        self.gone = self.consent(
            "weg@example.com",
            requested_at=earlier,
            status=NewsletterConsent.Status.UNSUBSCRIBED,
            unsubscribed_at=earlier,
        )
        self.foreign = self.consent(
            "oud@example.com", requested_at=earlier, tenant=self.other_tenant
        )

    def consent(self, email: str, **fields: object) -> NewsletterConsent:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "email": email,
            "source": "gift_signup",
            "text_version": "hlw-gift-v1",
        }
        values.update(fields)
        return NewsletterConsent.objects.create(**values)

    def statuses(self) -> dict[int, str]:
        return dict(NewsletterConsent.objects.values_list("pk", "status"))

    ALL = {"oud@example.com", "nieuw@example.com", "lezer@example.com", "weg@example.com"}

    def test_dry_run_lists_only_old_gift_pending_and_writes_nothing(self) -> None:
        before = self.statuses()
        found = confirm_legacy_pending(
            self.tenant, self.ALL, self.cutoff, source="handmatig_bakker", text_version="v"
        )
        self.assertEqual([c.pk for c in found], [self.old.pk])
        self.assertEqual(self.statuses(), before)
        self.assertFalse(NewsletterConsentEvent.objects.exists())

    def test_only_addresses_from_the_caller_are_considered(self) -> None:
        found = confirm_legacy_pending(
            self.tenant, {"nieuw@example.com"}, self.cutoff, source="s", text_version="v"
        )
        self.assertEqual(found, [])

    def test_apply_confirms_with_own_source_history_and_audit_but_no_mail(self) -> None:
        found = confirm_legacy_pending(
            self.tenant,
            self.ALL,
            self.cutoff,
            source="handmatig_bakker",
            text_version="v",
            apply=True,
        )
        self.assertEqual([c.pk for c in found], [self.old.pk])
        self.old.refresh_from_db()
        self.assertEqual(
            (self.old.status, self.old.source, self.old.text_version),
            ("confirmed", "handmatig_bakker", "v"),
        )
        self.assertIsNotNone(self.old.confirmed_at)
        event = NewsletterConsentEvent.objects.get(consent=self.old)
        self.assertEqual((event.status, event.source), ("confirmed", "handmatig_bakker"))
        self.assertTrue(
            ActivityLog.objects.filter(
                action="newsletter_confirmed", target_id=self.old.pk, tenant=self.tenant
            ).exists()
        )
        for untouched in (self.new, self.other_source, self.foreign):
            untouched.refresh_from_db()
            self.assertEqual(untouched.status, "pending")
        self.gone.refresh_from_db()
        self.assertEqual(self.gone.status, "unsubscribed")
        self.assertEqual(len(mail.outbox), 0)

    def test_missing_copy_or_naive_moment_fails_closed(self) -> None:
        with self.assertRaises(NewsletterConsentError):
            confirm_legacy_pending(self.tenant, self.ALL, self.cutoff, source="", text_version="v")
        with self.assertRaises(NewsletterConsentError):
            confirm_legacy_pending(
                self.tenant, self.ALL, datetime(2026, 5, 1), source="s", text_version="v"
            )
        self.assertEqual(NewsletterConsent.objects.get(pk=self.old.pk).status, "pending")
