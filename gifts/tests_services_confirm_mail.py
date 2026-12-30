from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, load_gift_token, make_gift_token
from gifts.services.issuance import issue_signup_gift
from gifts.services.links import gift_confirm_path
from gifts.services.mail_content import render_gift_confirm_mail
from gifts.services.referral import give_gift
from gifts.tests_services_referral import route_config
from products.models import Product


class GiftConfirmMailTests(FrozenTimeMixin, TwoTenantTestCase):
    """Bevestigmail na aanmelden: geen code, alleen het confirm-token in het fragment."""

    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        product = Product.objects.create(tenant=self.tenant, name="Desembrood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.grant, _ = issue_signup_gift(self.tenant, self.campaign.pk, "sam@example.com")
        self.grant.first_name = "Sam"
        self.grant.save(update_fields=["first_name"])

    def test_html_and_text_share_copy_and_hold_no_code_without_writes(self) -> None:
        with CaptureQueriesContext(connection) as queries:
            result = render_gift_confirm_mail(self.tenant, self.grant.pk)
        self.assertFalse(
            any(
                query["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
                for query in queries
            )
        )
        self.assertEqual(result.subject, f"Bevestig je aanmelding bij {self.tenant.name}")
        for body in (result.html, result.plain):
            self.assertIn("Hoi Sam, wat leuk dat je je hebt aangemeld.", body)
            self.assertNotIn("Van mij, voor jou", body)
            self.assertIn("Bevestig mijn aanmelding", body)
            self.assertIn("Zonder bevestiging ontvang je niets van ons.", body)
            self.assertIn("aangemeld via de website van", body)
            self.assertNotIn(self.grant.code, body)
            self.assertNotIn("cadeau=", body)
            self.assertNotIn("broodje houd", body)
        self.assertNotIn(">Afmelden<", result.html)

    def test_persoonlijke_alinea_letterlijk_in_html_en_tekst(self) -> None:
        alinea = (
            "Je krijgt af en toe een persoonlijk bericht van mij, Bakker Jansen, "
            "over ons brood. Afmelden kan altijd met één klik."
        )
        self.campaign.persoonlijke_alinea = f"  {alinea}  "
        self.campaign.save(update_fields=["persoonlijke_alinea"])
        result = render_gift_confirm_mail(self.tenant, self.grant.pk)
        self.assertIn(f"Van mij, voor jou\n{alinea}\n\n", result.plain)
        self.assertIn("Van mij, voor jou</strong>", result.html)
        self.assertIn(alinea, result.html)

    def test_link_carries_only_a_confirm_token_in_the_fragment(self) -> None:
        result = render_gift_confirm_mail(self.tenant, self.grant.pk)
        origin = f"https://{self.tenant.get_shop_domain()}"
        self.assertIn(f"{origin}/cadeau/aangemeld/#bevestig=", result.html)
        parts = urlsplit(gift_confirm_path(self.tenant, self.grant))
        self.assertEqual((parts.path, parts.query), ("/cadeau/aangemeld/", ""))
        token = parse_qs(parts.fragment)["bevestig"][0]
        self.assertEqual(load_gift_token(self.tenant, token, purpose="confirm"), self.grant)
        with self.assertRaises(InvalidGiftCredential):
            load_gift_token(self.tenant, token, purpose="checkout")
        encoded = urlencode([("bevestig", token)])
        self.assertIn(encoded, result.html)
        self.assertIn(encoded, result.plain)

    def test_greeting_without_first_name(self) -> None:
        self.grant.first_name = ""
        self.grant.save(update_fields=["first_name"])
        result = render_gift_confirm_mail(self.tenant, self.grant.pk)
        for body in (result.html, result.plain):
            self.assertIn("Hoi, wat leuk dat je je hebt aangemeld.", body)

    def test_other_tenant_and_expired_fail_closed(self) -> None:
        with self.assertRaises(InvalidGiftCredential):
            render_gift_confirm_mail(self.other_tenant, self.grant.pk)
        with patch("django.utils.timezone.now", return_value=self.grant.expires_at):
            with self.assertRaises(InvalidGiftCredential):
                render_gift_confirm_mail(self.tenant, self.grant.pk)

    def test_recipient_of_a_passed_on_gift_gets_no_confirm_mail(self) -> None:
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        share = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        with (
            override_settings(
                GIFT_REFERRAL_ROUTES=route_config(self.tenant, self.campaign),
                POSTMARK_SERVER_TOKEN="local-test-only",
            ),
            patch("gifts.services.mail_dispatch.enqueue"),
        ):
            give_gift(
                self.tenant,
                share,
                "bo@example.com",
                giver_name="Sam",
                first_name="Bo",
                send_requested=True,
            )
        recipient = GiftGrant.objects.get(tenant=self.tenant, email="bo@example.com")
        self.assertEqual(recipient.source, GiftGrant.Source.REFERRAL)
        with self.assertRaises(InvalidGiftCredential):
            render_gift_confirm_mail(self.tenant, recipient.pk)
        with self.assertRaises(InvalidGiftCredential):
            gift_confirm_path(self.tenant, recipient)
