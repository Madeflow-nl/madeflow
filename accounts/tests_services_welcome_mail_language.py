"""Welkomstmails in de taal van de klant (COMMIT_77C001)."""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from accounts.services import send_account_welcome_email, send_consumer_welcome_email
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.communication_models import CommunicationContext
from notifications.provider_metadata import CONTEXT_REF_FIELD

ADRES = "welkom@example.com"


class WelcomeMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        user = User.objects.create_user(username=ADRES, email=ADRES, password="geheim-123")
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Klant Twee", email=ADRES, language_preference="fr"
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
    def test_legacy_welcome_with_url_renders_in_customer_language(self) -> None:
        with translation.override("de"):
            talen = self.render_languages(
                lambda: send_account_welcome_email(self.account, "https://x/zet-wachtwoord/")
            )
            self.assertEqual(translation.get_language(), "de")
        self.assertEqual(talen, ["fr"])
        context = CommunicationContext.objects.get()
        self.assertTrue(context.event_key.startswith(f"account-welcome:{self.account.pk}:"))
        self.assertEqual(cast(Any, mail.outbox[0]).metadata[CONTEXT_REF_FIELD], str(context.pk))

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_consumer_welcome_uses_one_event_per_account_in_customer_language(self) -> None:
        with translation.override("en"):
            talen = self.render_languages(
                lambda: send_consumer_welcome_email(self.account, cast(Any, None))
            )
        self.assertEqual(talen, ["fr"])
        context = CommunicationContext.objects.get()
        self.assertEqual(
            (context.event_key, context.language), (f"welcome-consumer:{self.account.pk}", "fr")
        )
        # Eenmalig: een tweede aanroep stuurt niets en maakt geen tweede context.
        self.assertFalse(send_consumer_welcome_email(self.account, cast(Any, None)))
        self.assertEqual((len(mail.outbox), CommunicationContext.objects.count()), (1, 1))

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_keeps_dutch_without_reference(self) -> None:
        with translation.override("nl"):
            talen = self.render_languages(
                lambda: send_consumer_welcome_email(self.account, cast(Any, None))
            )
        self.assertEqual(talen, ["nl"])
        self.assertNotIn(CONTEXT_REF_FIELD, cast(Any, mail.outbox[0]).metadata)
