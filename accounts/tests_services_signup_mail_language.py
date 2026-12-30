"""Activatielink en queue-welkomst in de taal van de ontvanger (COMMIT_77C002)."""

from __future__ import annotations

import re
from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from accounts.services import enqueue_consumer_welcome
from accounts.services.consumer_signup import load_signup_context, send_signup_link
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.communication_models import CommunicationContext
from notifications.provider_metadata import CONTEXT_REF_FIELD

GAST = "gast@example.com"


class SignupMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])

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
    def test_activation_link_renders_in_guest_language_and_token_stays_valid(self) -> None:
        with translation.override("de"):
            talen = self.render_languages(
                lambda: send_signup_link(self.tenant, GAST, language="fr")
            )
            self.assertEqual(translation.get_language(), "de")
        self.assertEqual(talen, ["fr"])
        context = CommunicationContext.objects.get()
        self.assertEqual(context.language, "fr")
        self.assertTrue(context.event_key.startswith("signup-link:"))
        self.assertNotIn("gast", context.event_key)
        message = cast(Any, mail.outbox[0])
        self.assertEqual(message.metadata[CONTEXT_REF_FIELD], str(context.pk))
        token = re.search(r"/account/activeren/([^/\s\"]+)/", message.body)
        self.assertIsNotNone(token)
        signup = load_signup_context(cast(Any, token).group(1), self.tenant)
        self.assertEqual((cast(Any, signup).email, cast(Any, signup).language), (GAST, "fr"))

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_unreleased_guest_language_falls_back_to_tenant_default(self) -> None:
        self.assertEqual(
            self.render_languages(lambda: send_signup_link(self.tenant, GAST, language="es")),
            ["nl"],
        )
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        self.render_languages(
            lambda: send_signup_link(self.tenant, "twee@example.com", language="fr")
        )
        self.assertEqual(
            sorted(CommunicationContext.objects.values_list("language", flat=True)), ["nl", "nl"]
        )

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_sends_the_same_dutch_mail_without_reference(self) -> None:
        with translation.override("nl"):
            talen = self.render_languages(
                lambda: send_signup_link(self.tenant, GAST, language="fr")
            )
        self.assertEqual(talen, ["nl"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn(CONTEXT_REF_FIELD, cast(Any, mail.outbox[0]).metadata)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_queued_welcome_carries_the_customer_language_once(self) -> None:
        user = User.objects.create_user(username="klant@example.com", email="klant@example.com")
        klant = Customer.objects.create(
            tenant=self.tenant, name="Klant", email="klant@example.com", language_preference="fr"
        )
        account = CustomerAccount.objects.create(
            user=user, customer=klant, tenant=self.tenant, is_active=True
        )
        with (
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            enqueue_consumer_welcome(account)
            enqueue_consumer_welcome(account)
        self.assertEqual(enqueue.call_count, 1)
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertEqual(
            (context.event_key, context.language), (f"welcome-consumer:{account.pk}", "fr")
        )
        self.assertEqual(enqueue.call_args.kwargs["idempotency_key"], context.event_key)
