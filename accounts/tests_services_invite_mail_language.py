"""Account-uitnodiging en medewerkermail in de taal van de ontvanger (COMMIT_77C003)."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from accounts.services.consumer_invite import (
    load_consumer_invite_order,
    send_consumer_account_invite,
)
from core.models import TenantStaff
from core.services.staff_service import resend_password_link
from core.test_base import MadeFlowTestCase
from notifications.communication_models import CommunicationContext
from notifications.provider_metadata import CONTEXT_REF_FIELD
from orders.models import Order


class InviteAndStaffMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.customer.email = "klant@example.com"
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["email", "language_preference"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            language="fr",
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

    def member(self, language: str) -> TenantStaff:
        user = User.objects.create_user(username="lid@test.nl", email="lid@test.nl")
        user.set_unusable_password()
        user.save()
        return TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
            is_active=True,
            language_preference=language,
        )

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_invite_follows_order_language_and_token_stays_valid(self) -> None:
        with translation.override("de"):
            talen = self.render_languages(
                lambda: send_consumer_account_invite(self.order, self.tenant)
            )
            self.assertEqual(translation.get_language(), "de")
        self.assertEqual(talen, ["fr"])
        context = CommunicationContext.objects.get()
        self.assertEqual((context.language, context.recipient), ("fr", "klant@example.com"))
        self.assertTrue(context.event_key.startswith(f"account-invite:{self.order.pk}:"))
        self.assertNotIn("klant", context.event_key)
        message = cast(Any, mail.outbox[0])
        self.assertEqual(message.metadata[CONTEXT_REF_FIELD], str(context.pk))
        html = str(message.alternatives[0][0])
        token = re.search(r"/account/aanmaken/([^/\"'\s]+)/", html)
        self.assertIsNotNone(token)
        found = load_consumer_invite_order(cast(Any, token).group(1), self.tenant)
        self.assertEqual(cast(Any, found).pk, self.order.pk)

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_staff_mail_follows_work_language_never_the_actor(self) -> None:
        staff = self.member("en")
        with translation.override("fr"):
            talen = self.render_languages(
                lambda: resend_password_link(staff=staff, resent_by=self.user)
            )
            self.assertEqual(translation.get_language(), "fr")
        self.assertEqual(talen, ["en"])
        context = CommunicationContext.objects.get()
        self.assertEqual((context.language, context.recipient), ("en", "lid@test.nl"))
        self.assertTrue(context.event_key.startswith(f"staff-access:{staff.pk}:"))
        self.assertIn("/wachtwoord-instellen/", str(cast(Any, mail.outbox[0]).body))

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_or_unreleased_language_keeps_dutch(self) -> None:
        # Zonder context rendert hij onder de actieve (NL-)taal, zoals vroeger.
        talen = self.render_languages(lambda: send_consumer_account_invite(self.order, self.tenant))
        self.assertEqual([str(taal)[:2] for taal in talen], ["nl"])
        self.assertNotIn(CONTEXT_REF_FIELD, cast(Any, mail.outbox[0]).metadata)
        with override_settings(MAIL_CONTEXT_EMISSION=True):
            self.tenant.language_pack = "nl"
            self.tenant.save(update_fields=["language_pack"])
            staff = self.member("de")
            self.assertEqual(
                self.render_languages(
                    lambda: resend_password_link(staff=staff, resent_by=self.user)
                ),
                ["nl"],
            )
