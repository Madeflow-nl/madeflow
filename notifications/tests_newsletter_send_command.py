from __future__ import annotations

import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from core.test_base import TwoTenantTestCase
from notifications.tests_services_broadcast import routes

MODULE = "notifications.services.newsletter_send"
HTML = '<p>Nieuws</p><a href="{{{ pm:unsubscribe }}}">Afmelden</a>'
TEXT = "Nieuws\n\nAfmelden: {{{ pm:unsubscribe }}}\n"


class SendNewsletterCommandTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        self.enterContext(
            override_settings(
                NEWSLETTER_BROADCAST_ROUTES=routes(self.tenant.pk), POSTMARK_SERVER_TOKEN="t"
            )
        )
        self.enterContext(patch(f"{MODULE}.stream_unsubscribe_handling", return_value="Postmark"))
        self.enterContext(patch(f"{MODULE}.fetch_broadcast_suppressions", return_value=set()))

    def test_dry_run_by_default_and_send_refused_while_stream_is_postmark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html, text, lijst = Path(tmp, "m.html"), Path(tmp, "m.txt"), Path(tmp, "l.txt")
            html.write_text(HTML)
            text.write_text(TEXT)
            lijst.write_text("klant@example.com\n")
            out = StringIO()
            args = ["--tenant-slug", self.tenant.slug, "--html", str(html), "--text", str(text)]
            args += ["--subject", "Nieuws", "--tag", "t1", "--recipients", str(lijst)]
            call_command("send_newsletter", *args, stdout=out)
            self.assertIn("DRY-RUN", out.getvalue())
            self.assertIn("zou versturen", out.getvalue())
            with self.assertRaisesMessage(CommandError, "Custom"):
                call_command("send_newsletter", *args, "--send", stdout=out)
            self.assertEqual(mail.outbox, [])
            with self.assertRaises(CommandError):
                call_command("send_newsletter", *args[:1], "onbekend", *args[2:], stdout=out)
            text.write_text("Geen link")
            with self.assertRaisesMessage(CommandError, "plaatshouder"):
                call_command("send_newsletter", *args, stdout=out)
