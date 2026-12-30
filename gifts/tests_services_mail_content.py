from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, load_gift_token, make_gift_token
from gifts.services.issuance import issue_signup_gift
from gifts.services.links import gift_order_path, last_order_day
from gifts.services.mail_content import render_gift_mail, render_gift_preview
from gifts.services.referral import give_gift
from gifts.tests_services_referral import route_config
from products.models import Product


class GiftMailContentTests(FrozenTimeMixin, TwoTenantTestCase):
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

    def test_html_and_text_have_same_code_expiry_brand_and_absolute_links_without_writes(
        self,
    ) -> None:
        with CaptureQueriesContext(connection) as queries:
            result = render_gift_mail(self.tenant, self.grant.pk)
        self.assertFalse(
            any(
                query["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
                for query in queries
            )
        )
        for body in (result.html, result.plain):
            self.assertIn(self.grant.code, body)
            self.assertIn(self.tenant.name, body)
            self.assertIn("tot en met 3 augustus 2026", body)
            self.assertIn(f"https://{self.tenant.get_shop_domain()}/bestellen/start/#cadeau=", body)
            # Sinds sep 2026 bevestigt de aparte bevestigmail; hier niets meer daarover.
            self.assertNotIn("bevestig=", body)
            self.assertNotIn("/cadeau/bevestigen/", body)
            self.assertNotIn("bevestig je ook je aanmelding", body)
            self.assertNotIn("Afmelden voor onze berichten verandert niets", body)
        self.assertIn("Bestel mijn cadeaubroodje", result.html)
        self.assertNotIn("data:image", result.html)

    def test_code_sits_in_one_line_box_with_prefix_product_and_expiry(self) -> None:
        self.tenant.order_prefix = "KRS"
        self.tenant.save(update_fields=["order_prefix"])
        result = render_gift_mail(self.tenant, self.grant.pk)
        shown = f"KRS-{self.grant.code}"
        self.assertEqual(result.subject, "Een broodje als cadeautje, voor jou!")
        for body in (result.html, result.plain):
            self.assertIn(shown, body)
            self.assertIn("te bestellen tot en met 3 augustus 2026", body)
            self.assertNotIn("Bestel vóór", body)
            self.assertNotIn("1 × Desembrood", body)
            self.assertNotIn("—", body)
            self.assertNotIn("–", body)
        box_start = result.html.index("Jouw persoonlijke cadeaucode")
        box = result.html[box_start : result.html.index("</table>", box_start)]
        self.assertIn("dashed", box)
        self.assertIn("white-space: nowrap", box)
        self.assertIn("user-select: all", box)
        # In het vakje staat alleen de code: geen productregel, datum of tijd.
        self.assertNotIn("gratis", box)
        self.assertNotIn("2026", box)

    def test_order_day_is_the_last_whole_local_day_before_expiry(self) -> None:
        tz = timezone.get_current_timezone()
        for expires, expected in (
            (datetime(2026, 12, 25, 0, 0, tzinfo=tz), date(2026, 12, 24)),
            (datetime(2026, 12, 24, 14, 32, tzinfo=tz), date(2026, 12, 23)),
        ):
            self.assertEqual(last_order_day(expires), expected)

    def test_order_path_carries_only_the_checkout_token(self) -> None:
        path = gift_order_path(self.tenant, self.grant)
        parts = urlsplit(path)
        self.assertEqual((parts.path, parts.query), ("/bestellen/start/", ""))
        self.assertTrue(parts.fragment.startswith("cadeau="))
        fragment = parse_qs(parts.fragment)
        self.assertEqual(
            load_gift_token(self.tenant, fragment["cadeau"][0], purpose="checkout"), self.grant
        )
        self.assertEqual(sorted(fragment), ["cadeau"])
        self.assertNotIn(self.grant.code, path)
        self.assertNotIn(self.grant.email, path)

    def test_recipient_mail_orders_without_newsletter_confirmation(self) -> None:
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
            result = render_gift_mail(self.tenant, recipient.pk)
        self.assertEqual(
            sorted(parse_qs(urlsplit(gift_order_path(self.tenant, recipient)).fragment)),
            ["cadeau"],
        )
        for body in (result.html, result.plain):
            self.assertIn("/bestellen/start/#cadeau=", body)
            self.assertNotIn("bevestig=", body)
            self.assertNotIn("bevestig je ook", body)
            self.assertIn("Dit cadeau meldt je niet aan voor onze nieuwsbrieven.", body)
            self.assertNotIn("cadeaupagina", body)
        self.assertIn("Bestel mijn cadeaubroodje", result.html)

    def test_signup_and_recipient_mail_never_carry_the_share_block(self) -> None:
        """Doorgeven is een aparte mail na het ophalen, ook met alle vrijgaven open."""
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        routes = route_config(self.tenant, self.campaign)
        share = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        with (
            override_settings(
                GIFT_REFERRAL_ROUTES=routes,
                GIFT_SHARE_BLOCK_ROUTES=routes,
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
            mails = [
                render_gift_mail(self.tenant, self.grant.pk),
                render_gift_mail(self.tenant, recipient.pk),
            ]
        for result in mails:
            for body in (result.html, result.plain):
                self.assertNotIn("Een klein gebaar kan verder rijzen", body)
                self.assertNotIn("Geef een broodje door", body)
                self.assertNotIn("/cadeau/doorgeven/", body)

    def test_tenant_and_expiry_fail_without_rendering_secrets(self) -> None:
        with self.assertRaises(InvalidGiftCredential):
            render_gift_mail(self.other_tenant, self.grant.pk)
        with patch("django.utils.timezone.now", return_value=self.grant.expires_at):
            with self.assertRaises(InvalidGiftCredential):
                render_gift_mail(self.tenant, self.grant.pk)

    def test_preview_escapes_names_and_contains_only_placeholder_credentials(self) -> None:
        result = render_gift_preview(
            self.tenant, self.campaign.pk, giver_name="<script>x</script>", first_name="Anne & Noor"
        )
        self.assertNotIn("<script>", result.html)
        self.assertIn("&lt;script&gt;", result.html)
        self.assertIn("Anne &amp; Noor", result.html)
        self.assertIn("VOORBEELD-CODE", result.html)
        self.assertNotIn(self.grant.code, result.html + result.plain)
        self.assertIn("Dit cadeau meldt je niet aan", result.plain)
