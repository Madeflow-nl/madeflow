"""Account- en directe mails in de taal van de ontvanger (COMMIT_77)."""

from __future__ import annotations

import re
from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import override_settings
from django.utils import translation
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode

from accounts.models import CustomerAccount
from accounts.services import send_password_link
from accounts.services.magic_link import send_magic_link
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.communication_models import CommunicationContext
from notifications.provider_metadata import CONTEXT_REF_FIELD
from notifications.services import send_email
from notifications.services.communication_context import vastleg_mailcontext

ADRES = "klant@example.com"


class AccountMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        user = User.objects.create_user(username=ADRES, email=ADRES, password="geheim-123")
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Klant Een", email=ADRES, language_preference="fr"
        )
        self.account = CustomerAccount.objects.create(
            user=user, customer=self.klant, tenant=self.tenant, is_active=True
        )

    def render_languages(self, call: Any) -> list[str | None]:
        """Roep `call` aan en geef de taal waaronder elke template rendert."""
        from django.template.loader import render_to_string as echt

        talen: list[str | None] = []

        def meten(*args: Any, **kwargs: Any) -> str:
            talen.append(translation.get_language())
            return str(echt(*args, **kwargs))

        with patch("notifications.services.render_to_string", side_effect=meten):
            call()
        return talen

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_password_link_renders_in_customer_language_and_token_stays_valid(self) -> None:
        with translation.override("de"):
            talen = self.render_languages(lambda: send_password_link(self.account))
            self.assertEqual(translation.get_language(), "de")
        self.assertEqual(talen, ["fr"])
        context = CommunicationContext.objects.get()
        self.assertEqual((context.language, context.recipient), ("fr", ADRES))
        self.assertTrue(context.event_key.startswith(f"account-password-link:{self.account.pk}:"))
        bericht = mail.outbox[0]
        self.assertEqual(cast(Any, bericht).metadata[CONTEXT_REF_FIELD], str(context.pk))
        html = bericht.alternatives[0][0]  # type: ignore[union-attr]
        uid, token = re.search(r"wachtwoord-instellen/([^/]+)/([^/]+)/", str(html)).groups()  # type: ignore[union-attr]
        self.assertEqual(force_str(urlsafe_base64_decode(uid)), str(self.account.user.pk))
        self.assertTrue(default_token_generator.check_token(self.account.user, token))
        self.assertNotIn(token, context.event_key)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_magic_link_follows_customer_language(self) -> None:
        self.klant.language_preference = "en"
        self.klant.save(update_fields=["language_preference"])
        talen = self.render_languages(lambda: send_magic_link(self.tenant, ADRES))
        self.assertEqual(talen, ["en"])
        self.assertEqual(CommunicationContext.objects.get().language, "en")

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_keeps_old_rendering_without_reference(self) -> None:
        with translation.override("nl"):
            talen = self.render_languages(lambda: send_password_link(self.account))
        self.assertEqual(talen, ["nl"])
        self.assertNotIn(CONTEXT_REF_FIELD, cast(Any, mail.outbox[0]).metadata)

    def test_known_staff_and_shared_mailbox_and_language_restored_after_error(self) -> None:
        self.staff.language_preference = "en"
        self.staff.save(update_fields=["language_preference"])
        bakker = vastleg_mailcontext(
            tenant=self.tenant, event_key="direct:1", recipient="bakker@x.nl", staff=self.staff
        )
        winkel = vastleg_mailcontext(tenant=self.tenant, event_key="direct:1", recipient="w@x.nl")
        self.assertEqual((bakker.language, winkel.language), ("en", "nl"))
        from notifications.context import build_account_welcome_context

        context = {**build_account_welcome_context(self.account, "https://x"), "subject": "Test"}
        talen = self.render_languages(
            lambda: send_email(
                "notifications/account_welcome.html",
                context,
                "bakker@x.nl",
                tenant=self.tenant,
                communication_context=bakker,
            )
        )
        self.assertEqual(talen, ["en"])
        with (
            translation.override("de"),
            patch("notifications.services.render_to_string", side_effect=RuntimeError("kapot")),
        ):
            with self.assertRaises(RuntimeError):
                send_email(
                    "x.html",
                    context,
                    "bakker@x.nl",
                    tenant=self.tenant,
                    communication_context=bakker,
                )
            self.assertEqual(translation.get_language(), "de")
