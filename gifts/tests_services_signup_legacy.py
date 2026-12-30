from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core import mail
from django.core.management import CommandError, call_command
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.signup import request_gift_signup
from gifts.services.signup_legacy import legacy_pending_signups
from products.models import Product


class LegacyPendingSignupTests(FrozenTimeMixin, TwoTenantTestCase):
    """Alleen wie de oude cadeaumail echt kreeg, gaat zonder klik op de lijst."""

    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now() - timedelta(days=5),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.enterContext(patch("gifts.services.mail_dispatch.enqueue"))
        self.old = self.signup("oud@example.com")
        # Zoals de oude route: de cadeaumail met code is verstuurd, aanvraag nog pending.
        GiftDelivery.objects.filter(grant=self.old).update(
            delivery_key=f"gift:initial:{self.old.pk}", sent_at=timezone.now()
        )
        # Nieuwe route: alleen een bevestigmail, ook al valt hij vóór het moment.
        self.new = self.signup("nieuw@example.com")
        self.moment = timezone.now() + timedelta(hours=1)

    def signup(self, email: str) -> GiftGrant:
        result = request_gift_signup(
            self.tenant, self.campaign.pk, email, newsletter_requested=True
        )
        assert result.grant_id is not None
        return GiftGrant.objects.get(pk=result.grant_id)

    def status(self, email: str) -> str:
        return NewsletterConsent.objects.get(tenant=self.tenant, email=email).status

    def test_selects_only_signups_whose_old_gift_mail_was_sent(self) -> None:
        found = legacy_pending_signups(self.tenant, self.moment)
        self.assertEqual([c.email for c in found], ["oud@example.com"])
        self.assertEqual(self.status("oud@example.com"), "pending")
        legacy_pending_signups(self.tenant, self.moment, apply=True)
        self.assertEqual(self.status("oud@example.com"), "confirmed")
        self.assertEqual(self.status("nieuw@example.com"), "pending")
        self.assertEqual(
            NewsletterConsent.objects.get(tenant=self.tenant, email="oud@example.com").source,
            "handmatig_bakker",
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_old_signup_with_a_running_confirm_mail_is_left_to_the_own_click(self) -> None:
        GiftDelivery.objects.create(
            tenant=self.tenant, grant=self.old, delivery_key=f"gift:confirm-resend:{self.old.pk}:x"
        )
        self.assertEqual(legacy_pending_signups(self.tenant, self.moment, apply=True), [])
        self.assertEqual(self.status("oud@example.com"), "pending")

    def test_other_tenant_is_never_touched(self) -> None:
        self.assertEqual(legacy_pending_signups(self.other_tenant, self.moment, apply=True), [])
        self.assertEqual(self.status("oud@example.com"), "pending")

    def test_command_dry_run_shows_masked_address_and_request_time(self) -> None:
        moment = timezone.localtime(self.moment).strftime("%Y-%m-%dT%H:%M:%S")
        args = ["--tenant-slug", self.tenant.slug, "--requested-before", moment]
        out = StringIO()
        call_command("confirm_legacy_newsletter_pending", *args, stdout=out)
        text = out.getvalue()
        self.assertIn("oud***  aangevraagd ", text)
        self.assertNotIn("oud@example.com", text)
        self.assertNotIn("nie***", text)
        self.assertIn("1 aanmelding(en) zou bevestigen (dry-run)", text)
        self.assertEqual(self.status("oud@example.com"), "pending")
        call_command("confirm_legacy_newsletter_pending", *args, "--apply", stdout=StringIO())
        self.assertEqual(self.status("oud@example.com"), "confirmed")
        with self.assertRaises(CommandError):
            call_command(
                "confirm_legacy_newsletter_pending",
                "--tenant-slug",
                "bestaat-niet",
                "--requested-before",
                moment,
            )
