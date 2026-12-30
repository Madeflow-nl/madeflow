"""Bevestigen geeft de laatste editie; het opslagcommando (besluit productowner 15 dec 2026, 1a)."""

from __future__ import annotations

import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign
from gifts.services.credentials import make_gift_token
from gifts.services.signup import confirm_gift_signup, request_gift_signup
from notifications.models import LatestNewsletter
from notifications.services.newsletter_latest import store_latest_newsletter
from notifications.tests_services_broadcast import routes
from products.models import Product

HTML = '<p>Nieuws</p><img src="https://x.example/a.jpg"><a href="{{{ pm:unsubscribe }}}">Af</a>'
TEXT = "Nieuws\n\nAfmelden: {{{ pm:unsubscribe }}}\n"
ENQUEUE = "notifications.email_queue.enqueue.enqueue"


class ConfirmSignupSendsLatestTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        self.enterContext(
            override_settings(
                NEWSLETTER_BROADCAST_ROUTES=routes(self.tenant.pk), POSTMARK_SERVER_TOKEN="t"
            )
        )
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        store_latest_newsletter(self.tenant, tag="2026-12", subject="Kerst", html=HTML, text=TEXT)

    def test_click_plans_the_edition_once_after_the_gift_mail(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue"), patch(ENQUEUE) as welkom:
            result = request_gift_signup(
                self.tenant, self.campaign.pk, "anne@example.com", newsletter_requested=True
            )
            token = make_gift_token(self.tenant, result.grant_id or 0, purpose="confirm")
            with self.captureOnCommitCallbacks(execute=True):
                self.assertTrue(confirm_gift_signup(self.tenant, token))
            with self.captureOnCommitCallbacks(execute=True):
                self.assertTrue(confirm_gift_signup(self.tenant, token))
        welkom.assert_called_once()
        self.assertEqual(welkom.call_args.kwargs["recipient"], "anne@example.com")

    def test_signup_itself_and_unsubscribed_click_plan_no_edition(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue"), patch(ENQUEUE) as welkom:
            with self.captureOnCommitCallbacks(execute=True):
                result = request_gift_signup(
                    self.tenant, self.campaign.pk, "anne@example.com", newsletter_requested=True
                )
            welkom.assert_not_called()
            NewsletterConsent.objects.filter(tenant=self.tenant).update(
                status="unsubscribed", unsubscribed_at=timezone.now()
            )
            token = make_gift_token(self.tenant, result.grant_id or 0, purpose="confirm")
            with self.captureOnCommitCallbacks(execute=True):
                self.assertFalse(confirm_gift_signup(self.tenant, token))
        welkom.assert_not_called()


class SaveLatestCommandTests(TwoTenantTestCase):
    def test_dry_run_then_save_rewrites_cid_images_to_https(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html, text = Path(tmp, "m.html"), Path(tmp, "m.txt")
            html.write_text('<img src="cid:kerststol.jpg">{{{ pm:unsubscribe }}}')
            text.write_text("Afmelden: {{{ pm:unsubscribe }}}")
            args = [
                "bewaar_laatste_nieuwsbrief",
                f"--tenant-slug={self.tenant.slug}",
                f"--html={html}",
                f"--text={text}",
                "--subject=Kerst",
                "--tag=2026-12",
                "--beeld-basis=https://korenschoof.example/nieuwsbrief/2026-12/",
                "--verstuurd-op=2026-12-13",
            ]
            call_command(*args)
            self.assertFalse(LatestNewsletter.objects.exists())
            call_command(*args, "--bewaar")
            with self.assertRaises(CommandError):
                call_command(*args[:-2], "--beeld-basis=http://x/", "--bewaar")
        latest = LatestNewsletter.objects.get(tenant=self.tenant)
        self.assertIn(
            'src="https://korenschoof.example/nieuwsbrief/2026-12/kerststol.jpg"', latest.html
        )
        self.assertNotIn("cid:", latest.html)
        self.assertEqual(timezone.localtime(latest.sent_at).date().isoformat(), "2026-12-13")
