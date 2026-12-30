from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from anymail.exceptions import AnymailAPIError
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from customers.models import NewsletterConsent
from customers.services.newsletter_links import (
    load_unsubscribe_email,
    make_mailbox_unsubscribe_url,
)
from notifications.exceptions import MailPermanent
from notifications.models import BroadcastDelivery, NewsletterSend
from notifications.services.newsletter_send import (
    NewsletterContent,
    NewsletterSendError,
    audience_recipients,
    load_newsletter_content,
    read_recipients,
    send_newsletter,
)
from notifications.tests_services_broadcast import routes

MODULE = "notifications.services.newsletter_send"
HTML = '<p>Nieuws</p><img src="cid:logo"><a href="{{{ pm:unsubscribe }}}">Afmelden</a>'
TEXT = "Nieuws\n\nAfmelden: {{{ pm:unsubscribe }}}\n"
FROM = "Bakkerij <nieuws@mail.example.com>"


class NewsletterSendTests(TwoTenantTestCase):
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
        self.mode = self.enterContext(
            patch(f"{MODULE}.stream_unsubscribe_handling", return_value="Custom")
        )
        self.suppressed = self.enterContext(
            patch(f"{MODULE}.fetch_broadcast_suppressions", return_value={"stil@example.com"})
        )
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="weg@example.com",
            status="unsubscribed",
            unsubscribed_at=timezone.now(),
        )
        self.content = NewsletterContent("Nieuws uit de bakkerij", HTML, TEXT)
        self.lines: list[str] = []
        self.recipients = [
            "Klant@Example.com",
            "klant@example.com",
            "weg@example.com",
            "stil@example.com",
            "geen-adres",
            "tweede@example.com",
        ]

    def run_send(
        self, *, send: bool = False, limit: int | None = None, from_email: str = FROM
    ) -> dict[str, int]:
        totals = send_newsletter(
            self.tenant,
            self.content,
            self.recipients,
            tag="nb-2026-12",
            from_email=from_email,
            send=send,
            limit=limit,
            pause=0,
            report=self.lines.append,
        )
        return dict(totals)

    def test_dry_run_sends_nothing_and_skips_unsubscribed_suppressed_and_invalid(self) -> None:
        totals = self.run_send()
        self.assertEqual(totals, {"zou versturen": 2, "overgeslagen": 3})
        self.assertEqual(mail.outbox, [])
        self.assertFalse(NewsletterSend.objects.exists())
        self.assertTrue(any("afgemeld" in line for line in self.lines))
        self.assertTrue(any("suppressie bij Postmark" in line for line in self.lines))

    # De link bevat een tijdstempel per seconde; zonder vaste klok verschilt hij soms.
    @patch("django.core.signing.time.time", new=lambda: 1_800_000_000.0)
    def test_send_fills_own_link_and_both_headers_and_restart_never_sends_twice(self) -> None:
        self.assertEqual(self.run_send(send=True), {"verstuurd": 2, "overgeslagen": 3})
        self.assertEqual(len(mail.outbox), 2)
        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        html = str(msg.alternatives[0][0])
        self.assertEqual(msg.to, ["klant@example.com"])
        url = msg.extra_headers["List-Unsubscribe"].strip("<>")
        self.assertEqual(url, make_mailbox_unsubscribe_url(self.tenant, "klant@example.com"))
        self.assertEqual(msg.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        self.assertIn(url, msg.body)
        self.assertIn(url, html)
        self.assertNotIn("pm:unsubscribe", str(msg.body) + html)
        self.assertEqual(getattr(msg, "esp_extra", {}), {"MessageStream": "newsletter"})
        token = url.rstrip("/").rsplit("/", 1)[-1]
        self.assertEqual(load_unsubscribe_email(self.tenant, token), "klant@example.com")
        self.assertEqual(
            NewsletterSend.objects.filter(tenant=self.tenant, status="verstuurd").count(), 2
        )
        self.assertEqual(self.run_send(send=True), {"al verstuurd": 2, "overgeslagen": 3})
        self.assertEqual(len(mail.outbox), 2)

    def test_row_left_busy_is_reported_uncertain_and_not_resent(self) -> None:
        NewsletterSend.objects.create(
            tenant=self.tenant, tag="nb-2026-12", email="klant@example.com", status="bezig"
        )
        NewsletterSend.objects.create(
            tenant=self.other_tenant,
            tag="nb-2026-12",
            email="tweede@example.com",
            status="verstuurd",
        )
        totals = self.run_send(send=True)
        self.assertEqual(totals["onzeker"], 1)
        self.assertEqual([m.to for m in mail.outbox], [["tweede@example.com"]])

    def test_send_refuses_unless_stream_is_custom_and_suppressions_load(self) -> None:
        self.mode.return_value = "Postmark"
        with self.assertRaisesMessage(NewsletterSendError, "Custom"):
            self.run_send(send=True)
        self.assertEqual(self.run_send()["zou versturen"], 2)
        self.mode.return_value = "Custom"
        self.suppressed.side_effect = MailPermanent("weg")
        with self.assertRaises(NewsletterSendError):
            self.run_send(send=True)
        self.assertEqual(mail.outbox, [])
        with override_settings(NEWSLETTER_BROADCAST_ROUTES={}):
            with self.assertRaises(NewsletterSendError):
                self.run_send()
        with self.assertRaisesMessage(NewsletterSendError, "afzender"):
            self.run_send(from_email="Bakkerij <bakker@elders.example>")

    def test_limit_and_provider_failures_stop_fail_closed(self) -> None:
        self.assertEqual(self.run_send(limit=1)["zou versturen"], 1)
        self.recipients = ["a@example.com", "b@example.com", "c@example.com", "d@example.com"]
        with patch.object(EmailMultiAlternatives, "send", side_effect=AnymailAPIError("stuk")):
            with self.assertRaisesMessage(NewsletterSendError, "achter elkaar mislukt"):
                self.run_send(send=True)
        self.assertEqual(
            NewsletterSend.objects.filter(tenant=self.tenant, status="mislukt").count(), 3
        )
        self.assertEqual(self.run_send(send=True)["verstuurd"], 4)

    def test_content_needs_placeholder_in_html_and_text_and_known_inline_cid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html, text, logo = Path(tmp, "m.html"), Path(tmp, "m.txt"), Path(tmp, "logo.png")
            html.write_text(HTML)
            text.write_text("Geen link")
            logo.write_bytes(b"\x89PNG\r\n\x1a\n")
            with self.assertRaisesMessage(NewsletterSendError, "tekst"):
                load_newsletter_content(subject="S", html_path=html, text_path=text)
            text.write_text("Afmelden: {{ afmeldlink }}")
            content = load_newsletter_content(
                subject="S", html_path=html, text_path=text, inline=[f"{logo}:logo"]
            )
            self.assertEqual(content.inline[0].cid, "logo")
            with self.assertRaises(NewsletterSendError):
                load_newsletter_content(
                    subject="S", html_path=html, text_path=text, inline=[f"{logo}:anders"]
                )
            lijst = Path(tmp, "lijst.txt")
            lijst.write_text("# kop\n A@Example.com \n\nb@example.com\n")
            self.assertEqual(read_recipients(lijst), ["a@example.com", "b@example.com"])

    def test_audience_is_confirmed_consent_of_this_tenant_only(self) -> None:
        for tenant in (self.tenant, self.other_tenant):
            NewsletterConsent.objects.create(
                tenant=tenant,
                email=f"lid{tenant.pk}@example.com",
                status="confirmed",
                confirmed_at=timezone.now(),
                source="test",
                text_version="v1",
            )
        self.assertEqual(
            audience_recipients(self.tenant, "bevestigd"), [f"lid{self.tenant.pk}@example.com"]
        )
        with self.assertRaises(NewsletterSendError):
            audience_recipients(self.tenant, "iedereen")

    def test_sent_mail_gets_broadcast_delivery_for_the_unsubscribe_webhook(self) -> None:
        def fake_send(msg: EmailMultiAlternatives) -> int:
            msg.anymail_status = SimpleNamespace(message_id=f"pm-{msg.to[0]}")  # type: ignore[attr-defined]
            return 1

        self.recipients = ["klant@example.com"]
        with patch.object(EmailMultiAlternatives, "send", fake_send):
            self.run_send(send=True)
        delivery = BroadcastDelivery.objects.get(tenant=self.tenant)
        self.assertEqual((delivery.email, delivery.stream), ("klant@example.com", "newsletter"))
        row = NewsletterSend.objects.get(tenant=self.tenant, email="klant@example.com")
        self.assertEqual(row.provider_message_id, "pm-klant@example.com")
