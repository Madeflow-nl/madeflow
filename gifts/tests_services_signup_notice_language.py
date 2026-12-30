"""Cadeau-aanmelding (bakkermail) in de standaardtaal van de bakkerij (COMMIT_77C004)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.signup_notice import send_signup_notice
from notifications.communication_models import CommunicationContext
from products.models import Product


class GiftSignupNoticeLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "de"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["language_pack", "default_language", "notification_email"])
        nu = timezone.now()
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=nu,
            ends_at=nu + timedelta(days=10),
        )
        self.grant = GiftGrant.objects.create(
            tenant=self.tenant,
            campaign=campaign,
            product=product,
            email="anne@example.com",
            first_name="Anne",
            issued_at=nu,
            expires_at=nu + timedelta(days=90),
        )

    def render_languages(self) -> list[str | None]:
        from django.template.loader import render_to_string as echt

        talen: list[str | None] = []

        def meten(*args: Any, **kwargs: Any) -> str:
            talen.append(translation.get_language())
            return str(echt(*args, **kwargs))

        with patch("notifications.services.render_to_string", side_effect=meten):
            send_signup_notice(self.tenant.pk, self.grant.pk)
        return talen

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_notice_uses_tenant_default_never_visitor_and_repeats_same_context(self) -> None:
        with translation.override("fr"):
            self.assertEqual(self.render_languages(), ["de"])
            self.assertEqual(translation.get_language(), "fr")
        self.render_languages()
        context = CommunicationContext.objects.get()
        self.assertEqual(
            (context.language, context.event_key, context.recipient),
            ("de", f"gift-signup-notice:{self.grant.pk}", "bakker@example.com"),
        )

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_keeps_dutch(self) -> None:
        self.assertEqual([str(taal)[:2] for taal in self.render_languages()], ["nl"])
