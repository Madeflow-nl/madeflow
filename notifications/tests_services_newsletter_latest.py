"""De laatste nieuwsbrief als losse mail na bevestigen (besluit productowner 15 dec 2026, 1a)."""

from __future__ import annotations

from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from customers.models import NewsletterConsent
from customers.services.newsletter_links import load_unsubscribe_email
from notifications.email_queue._renderers_newsletter import (
    bewaar_welkom_verstuurd,
    render_newsletter_latest,
)
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, NA_VERZENDEN_REGISTRY
from notifications.exceptions import MailPermanent
from notifications.models import LatestNewsletter, NewsletterSend
from notifications.services.newsletter_latest import (
    personalize,
    schedule_latest_newsletter,
    store_latest_newsletter,
)
from notifications.tests_services_broadcast import routes

HTML = '<p>Nieuws</p><img src="https://x.example/a.jpg"><a href="{{{ pm:unsubscribe }}}">Af</a>'
TEXT = "Nieuws\n\nAfmelden: {{{ pm:unsubscribe }}}\n"
ENQUEUE = "notifications.email_queue.enqueue.enqueue"


class LatestNewsletterTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.email_provider = "postmark"
            tenant.sender_domain = "mail.example.com"
            tenant.save()
        self.enterContext(
            override_settings(
                NEWSLETTER_BROADCAST_ROUTES=routes(self.tenant.pk), POSTMARK_SERVER_TOKEN="t"
            )
        )
        self.consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="anne@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="gift_mail_click",
            text_version="hlw-gift-v1",
        )

    def set_status(self, status: str) -> None:
        """Zet de rij in een toestand die de databasebeperking toestaat."""
        NewsletterConsent.objects.filter(pk=self.consent.pk).update(
            status=status,
            confirmed_at=timezone.now() if status == "confirmed" else None,
            unsubscribed_at=timezone.now() if status == "unsubscribed" else None,
        )

    def store(self, tag: str = "2026-12") -> LatestNewsletter:
        return store_latest_newsletter(
            self.tenant, tag=tag, subject="Kerst", html=HTML, text=TEXT, sent_at=timezone.now()
        )

    def test_store_replaces_the_one_row_and_checks_placeholder_and_images(self) -> None:
        first = self.store("2026-11")
        second = self.store("2026-12")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(LatestNewsletter.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(LatestNewsletter.objects.get(tenant=self.tenant).tag, "2026-12")
        with self.assertRaises(ValueError):
            store_latest_newsletter(self.tenant, tag="t", subject="s", html="x", text=TEXT)
        with self.assertRaises(ValueError):
            store_latest_newsletter(
                self.tenant, tag="t", subject="s", html=HTML + '<img src="cid:a.jpg">', text=TEXT
            )

    def test_schedules_one_broadcast_mail_after_the_gift_mail(self) -> None:
        latest = self.store()
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(schedule_latest_newsletter(self.tenant, "Anne@Example.com"))
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "newsletter_latest")
        self.assertEqual(kwargs["mail_classification"], "broadcast")
        self.assertEqual(kwargs["newsletter_consent_id"], self.consent.pk)
        self.assertEqual(kwargs["recipient"], "anne@example.com")
        self.assertEqual(kwargs["context_ids"], {"edition_id": latest.pk})
        self.assertEqual(kwargs["idempotency_key"], f"nl-welkom:2026-12:{self.consent.pk}")
        self.assertGreaterEqual(kwargs["countdown"], 60)

    def test_nothing_without_edition_route_confirmation_or_when_already_received(self) -> None:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
            self.store()
            self.set_status("pending")
            self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
            self.set_status("unsubscribed")
            self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
            self.set_status("confirmed")
            NewsletterSend.objects.create(
                tenant=self.tenant, tag="2026-12", email="anne@example.com", status="verstuurd"
            )
            self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
            NewsletterSend.objects.all().delete()
            with override_settings(NEWSLETTER_BROADCAST_ROUTES={}):
                self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
        enqueue.assert_not_called()

    def test_other_tenant_edition_is_never_used(self) -> None:
        store_latest_newsletter(self.other_tenant, tag="x", subject="Ander", html=HTML, text=TEXT)
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
        enqueue.assert_not_called()

    def test_renderer_gives_the_own_unsubscribe_link_in_html_and_text(self) -> None:
        latest = self.store()
        ctx = {"edition_id": latest.pk, "newsletter_consent_id": self.consent.pk}
        subject, html, text, sender = render_newsletter_latest(self.tenant.pk, ctx)
        self.assertEqual(subject, "Kerst")
        self.assertNotIn("pm:unsubscribe", html + text)
        url = html.split('href="')[1].split('"')[0]
        self.assertIn(url, text)
        self.assertEqual(
            load_unsubscribe_email(self.tenant, url.rstrip("/").rsplit("/", 1)[-1]),
            "anne@example.com",
        )
        self.assertIn("mail.example.com", sender)

    def test_renderer_refuses_unconfirmed_unknown_and_already_received(self) -> None:
        latest = self.store()
        ctx = {"edition_id": latest.pk, "newsletter_consent_id": self.consent.pk}
        NewsletterSend.objects.create(
            tenant=self.tenant, tag="2026-12", email="anne@example.com", status="verstuurd"
        )
        with self.assertRaises(MailPermanent):
            render_newsletter_latest(self.tenant.pk, ctx)
        NewsletterSend.objects.all().delete()
        self.set_status("unsubscribed")
        with self.assertRaises(MailPermanent):
            render_newsletter_latest(self.tenant.pk, ctx)
        with self.assertRaises(MailPermanent):
            render_newsletter_latest(self.other_tenant.pk, ctx)
        with self.assertRaises(MailPermanent):
            render_newsletter_latest(self.tenant.pk, {"edition_id": 0})

    def test_after_send_hook_records_the_edition_so_a_rerun_skips(self) -> None:
        latest = self.store()
        ctx = {"edition_id": latest.pk, "newsletter_consent_id": self.consent.pk}
        self.assertIn("newsletter_latest", MAIL_TYPE_REGISTRY)
        self.assertIs(NA_VERZENDEN_REGISTRY["newsletter_latest"], bewaar_welkom_verstuurd)
        bewaar_welkom_verstuurd(self.tenant.pk, ctx, "msg-1")
        bewaar_welkom_verstuurd(self.tenant.pk, ctx, "msg-1")
        row = NewsletterSend.objects.get(tenant=self.tenant, tag="2026-12")
        self.assertEqual((row.status, row.email), ("verstuurd", "anne@example.com"))
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(schedule_latest_newsletter(self.tenant, "anne@example.com"))
        enqueue.assert_not_called()

    def test_rendered_mail_passes_the_broadcast_gate(self) -> None:
        from django.core.mail import EmailMultiAlternatives

        from notifications.services.broadcast import prepare_broadcast

        latest = self.store()
        ctx = {"edition_id": latest.pk, "newsletter_consent_id": self.consent.pk}
        subject, html, text, sender = render_newsletter_latest(self.tenant.pk, ctx)
        msg = EmailMultiAlternatives(subject, text, sender, ["anne@example.com"])
        msg.attach_alternative(html, "text/html")
        route = prepare_broadcast(msg, self.tenant, consent_id=self.consent.pk)
        self.assertEqual(msg.esp_extra["MessageStream"], route["stream"])  # type: ignore[attr-defined]
        self.assertIn("List-Unsubscribe", msg.extra_headers)

    def test_personalize_fills_both_placeholders_and_refuses_leftovers(self) -> None:
        latest = self.store()
        html, text = personalize(latest, "https://shop.example/afmelden/abc/")
        self.assertIn('href="https://shop.example/afmelden/abc/"', html)
        self.assertIn("Afmelden: https://shop.example/afmelden/abc/", text)
        latest.html = HTML + "pm:unsubscribe-rest"
        with self.assertRaises(MailPermanent):
            personalize(latest, "https://shop.example/afmelden/abc/")
