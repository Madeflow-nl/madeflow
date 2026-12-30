from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from unittest.mock import ANY, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from django.test import Client, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.credentials import load_gift_token, make_gift_token
from gifts.services.referral import give_gift, recipient_fingerprint
from gifts.services.signup import request_gift_signup
from gifts.tests_services_referral import route_config
from products.models import Product


class GiftParticipantHttpTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        product = Product.objects.create(tenant=self.tenant, name="Brood")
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
        result = request_gift_signup(
            self.tenant,
            self.campaign.pk,
            "sam@example.com",
            newsletter_requested=True,
            first_name="Sam",
        )
        assert result.grant_id is not None
        self.grant = GiftGrant.objects.get(tenant=self.tenant, pk=result.grant_id)
        self.host = self.tenant.get_shop_domain()
        self.browser = Client(
            enforce_csrf_checks=True, HTTP_HOST=self.host, HTTP_ORIGIN=f"https://{self.host}"
        )
        self.confirm_token = make_gift_token(self.tenant, self.grant.pk, purpose="confirm")
        self.confirm_url = f"/cadeau/bevestigen/{self.confirm_token}/"
        self.share_url = (
            f"/cadeau/doorgeven/{make_gift_token(self.tenant, self.grant.pk, purpose='share')}/"
        )
        self.enterContext(
            override_settings(
                GIFT_REFERRAL_ROUTES=route_config(self.tenant, self.campaign),
                POSTMARK_SERVER_TOKEN="local-test-only",
            )
        )

    def post(self, url: str, data: dict[str, str]) -> Any:
        payload = {**data, "csrfmiddlewaretoken": self.browser.cookies["csrftoken"].value}
        return self.browser.post(
            url, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
        )

    def click(self, token: str, client: Client | None = None) -> Any:
        """Wat de webshop-JS doet: cookie ophalen en daarna één JSON-POST."""
        client = client or self.browser
        client.get("/cadeau/bevestig/", secure=True)
        return client.post(
            "/cadeau/bevestig/",
            json.dumps({"token": token}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
            secure=True,
        )

    def recipient(self) -> GiftGrant:
        share = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        with patch("gifts.services.mail_dispatch.enqueue"):
            give_gift(
                self.tenant,
                share,
                "bo@example.com",
                giver_name="Sam",
                first_name="Bo",
                send_requested=True,
            )
        return GiftGrant.objects.get(tenant=self.tenant, email="bo@example.com")

    def test_old_link_get_redirects_to_order_flow_and_mutates_nothing(self) -> None:
        self.campaign.is_active = False
        self.campaign.save()
        response = self.browser.get(self.confirm_url, secure=True)
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response["Location"])
        self.assertEqual((location.path, location.query), ("/bestellen/start/", ""))
        fragment = parse_qs(location.fragment)
        self.assertEqual(sorted(fragment), ["bevestig", "cadeau"])
        self.assertEqual(
            load_gift_token(self.tenant, fragment["cadeau"][0], purpose="checkout"), self.grant
        )
        self.assertNotIn(self.grant.code, response["Location"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Referrer-Policy"], "strict-origin")
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(GiftDelivery.objects.filter(tenant=self.tenant).count(), 1)
        # Een POST op de oude link bestaat niet meer (CSRF of methode weigert).
        self.assertIn(self.browser.post(self.confirm_url, secure=True).status_code, (403, 405))

    def test_old_recipient_link_carries_no_confirmation(self) -> None:
        bo = self.recipient()
        url = f"/cadeau/bevestigen/{make_gift_token(self.tenant, bo.pk, purpose='confirm')}/"
        response = self.browser.get(url, secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sorted(parse_qs(urlsplit(response["Location"]).fragment)), ["cadeau"])

    def test_scanner_gets_of_both_endpoints_never_confirm(self) -> None:
        for url in (self.confirm_url, "/cadeau/bevestig/", "/bestellen/start/"):
            status = Client(HTTP_HOST=self.host).get(url, secure=True).status_code
            self.assertIn(status, (200, 204, 302))
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")

    def test_thank_you_page_renders_all_states_and_mutates_nothing(self) -> None:
        # Ook een token in de querystring (in plaats van het fragment) bevestigt niets.
        for url in ("/cadeau/aangemeld/", f"/cadeau/aangemeld/?bevestig={self.confirm_token}"):
            response = Client(HTTP_HOST=self.host).get(url, secure=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertIn("csrftoken", response.cookies)
            self.assertContains(response, '<meta name="robots" content="noindex, nofollow">')
            self.assertNotContains(response, self.confirm_token)
            for state in ("busy", "done", "ask", "invalid", "error"):
                self.assertContains(response, f'data-state="{state}" hidden')
            self.assertContains(response, "Dank je wel, je bent aangemeld")
            self.assertContains(response, "Ja, ik meld me aan")
            self.assertContains(response, "js/webshop/gift-confirm-page.js")
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")
        self.assertEqual(GiftDelivery.objects.filter(tenant=self.tenant).count(), 1)

    def test_click_after_an_unsubscribe_answers_409_without_resubscribing(self) -> None:
        NewsletterConsent.objects.filter(tenant=self.tenant).update(
            status="unsubscribed", unsubscribed_at=timezone.now()
        )
        self.assertEqual(self.click(self.confirm_token).status_code, 409)
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "unsubscribed")
        self.assertFalse(
            GiftDelivery.objects.filter(tenant=self.tenant, delivery_key__startswith="gift:initial")
        )

    def test_click_when_campaign_is_full_answers_410_without_gift(self) -> None:
        """B9: alleen bevestigde aanmeldingen tellen; vol bij de klik = 410, geen cadeau."""
        from gifts.services.issuance import issue_signup_gift

        self.campaign.issuance_limit = 1
        self.campaign.save(update_fields=["issuance_limit"])
        ander, _ = issue_signup_gift(self.tenant, self.campaign.pk, "ander@example.com")
        GiftGrant.objects.filter(pk=ander.pk).update(confirmed_at=timezone.now())
        self.assertEqual(self.click(self.confirm_token).status_code, 410)
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")
        self.assertFalse(
            GiftDelivery.objects.filter(tenant=self.tenant, delivery_key__startswith="gift:initial")
        )

    def test_confirm_page_has_a_full_state(self) -> None:
        response = self.browser.get("/cadeau/aangemeld/", secure=True)
        self.assertContains(response, 'data-state="full" hidden')
        self.assertContains(response, "De cadeaubroodjes zijn op")
        self.assertContains(response, "contact met ons op")

    def test_thank_you_page_refuses_posts(self) -> None:
        self.browser.get("/cadeau/aangemeld/", secure=True)
        post = self.browser.post(
            "/cadeau/aangemeld/",
            {"token": self.confirm_token},
            HTTP_X_CSRFTOKEN=self.browser.cookies["csrftoken"].value,
            secure=True,
        )
        self.assertEqual(post.status_code, 405)
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")

    def test_mail_click_post_confirms_exactly_once(self) -> None:
        for _ in range(3):
            self.assertEqual(self.click(self.confirm_token).status_code, 204)
        consent = NewsletterConsent.objects.get(tenant=self.tenant)
        self.assertEqual((consent.status, consent.source), ("confirmed", "gift_mail_click"))
        events = NewsletterConsentEvent.objects.filter(tenant=self.tenant, status="confirmed")
        self.assertEqual(events.count(), 1)
        # Bevestigmail bij aanmelden, daarna precies één cadeaumail na de klik.
        keys = sorted(
            GiftDelivery.objects.filter(tenant=self.tenant).values_list("delivery_key", flat=True)
        )
        self.assertEqual(keys, [f"gift:confirm:{self.grant.pk}", f"gift:initial:{self.grant.pk}"])

    def test_mail_click_needs_csrf_exact_origin_and_confirm_scope(self) -> None:
        self.browser.get("/cadeau/bevestig/", secure=True)
        no_csrf = self.browser.post(
            "/cadeau/bevestig/",
            json.dumps({"token": self.confirm_token}),
            content_type="application/json",
            secure=True,
        )
        foreign = Client(
            enforce_csrf_checks=True, HTTP_HOST=self.host, HTTP_ORIGIN="https://evil.example"
        )
        checkout = make_gift_token(self.tenant, self.grant.pk, purpose="checkout")
        self.assertEqual(no_csrf.status_code, 403)
        self.assertEqual(self.click(self.confirm_token, foreign).status_code, 403)
        self.assertEqual(self.click(checkout).status_code, 400)
        self.assertEqual(self.click(self.grant.code).status_code, 400)
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")

    def test_recipient_click_never_subscribes(self) -> None:
        bo = self.recipient()
        token = make_gift_token(self.tenant, bo.pk, purpose="confirm")
        response = self.click(token)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("bo@example.com", response.content.decode())
        self.assertFalse(
            NewsletterConsent.objects.filter(tenant=self.tenant, email="bo@example.com").exists()
        )

    def test_code_and_other_tenant_cannot_open_personal_links(self) -> None:
        for url, host in (
            (f"/cadeau/bevestigen/{self.grant.code}/", self.host),
            (self.confirm_url, self.OTHER_DOMAIN),
        ):
            response = self.browser.get(url, HTTP_HOST=host, secure=True)
            self.assertEqual(response.status_code, 404)
            self.assertNotContains(response, self.grant.code, status_code=404)
            self.assertContains(response, "Deze cadeaulink werkt niet meer", status_code=404)
            self.assertIn("no-store", response["Cache-Control"])

    def test_share_form_prefills_giver_first_name_server_side(self) -> None:
        response = self.browser.get(self.share_url, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="giver_name"')
        self.assertEqual(response.context["form_data"]["giver_name"], "Sam")
        self.assertContains(response, 'value="Sam"')

    def test_share_form_keeps_a_deliberately_emptied_giver_name(self) -> None:
        self.browser.get(self.share_url, secure=True)
        data = {"email": "anne@example.com", "giver_name": "", "first_name": "Anne"}
        response = self.post(self.share_url + "voorbeeld/", data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.context["form_data"]["giver_name"], "")

    def test_preview_then_native_share_and_retry_creates_one_new_recipient(self) -> None:
        form = self.browser.get(self.share_url, secure=True)
        self.assertContains(form, "Bekijk de cadeaumail")
        self.assertEqual(form.content.decode().count('class="btn-pay'), 1)
        data = {"email": "anne@example.com", "giver_name": "Sam", "first_name": "Anne <script>"}
        preview = self.post(self.share_url + "voorbeeld/", data)
        self.assertContains(preview, "VOORBEELD-CODE")
        self.assertNotContains(preview, "Anne <script>")
        self.assertContains(preview, "Anne &lt;script&gt;")
        self.assertEqual(preview.content.decode().count('class="btn-pay'), 1)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)
        refused = self.post(self.share_url, data)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)
        for _ in range(2):
            response = self.post(self.share_url, {**data, "send_requested": "true"})
            self.assertContains(response, "Je cadeautje is onderweg")
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 2)
        self.assertEqual(GiftDelivery.objects.filter(tenant=self.tenant).count(), 2)
        self.assertFalse(
            NewsletterConsent.objects.filter(tenant=self.tenant, email="anne@example.com").exists()
        )

    def share_trail(self) -> list[tuple[str, dict[str, Any]]]:
        return list(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                target_type="gift_grant",
                target_id=self.grant.pk,
                action__startswith="gift_share",
            )
            .order_by("pk")
            .values_list("action", "changes")
        )

    def test_share_attempts_leave_a_trail_with_reason_but_never_the_address(self) -> None:
        self.browser.get(self.share_url, secure=True)
        self.assertEqual(self.share_trail(), [])
        data = {"email": "anne@example.com", "giver_name": "Sam", "first_name": "Anne"}
        self.post(self.share_url + "voorbeeld/", data)
        refused = self.post(self.share_url, data)
        self.assertEqual(refused.status_code, 400)
        own = self.post(
            self.share_url, {**data, "email": "sam@example.com", "send_requested": "true"}
        )
        self.assertContains(own, "kan nu niet worden doorgegeven", status_code=400)
        self.assertEqual(
            self.share_trail(),
            [
                ("gift_share_preview", {"ontvanger": recipient_fingerprint("anne@example.com")}),
                ("gift_share_failed", {"reason": "invoer_ongeldig", "velden": ["send_requested"]}),
                (
                    "gift_share_failed",
                    {
                        "reason": "ontvanger_heeft_cadeau",
                        "ontvanger": recipient_fingerprint("sam@example.com"),
                    },
                ),
            ],
        )
        self.assertNotIn("@", json.dumps(self.share_trail()))

    def test_successful_share_only_writes_the_existing_gift_shared(self) -> None:
        self.browser.get(self.share_url, secure=True)
        data = {"email": "anne@example.com", "giver_name": "Sam", "first_name": "Anne"}
        response = self.post(self.share_url, {**data, "send_requested": "true"})
        self.assertContains(response, "Je cadeautje is onderweg")
        self.assertEqual(self.share_trail(), [("gift_shared", {"recipient_grant_id": ANY})])

    def test_foreign_or_invalid_token_writes_no_trail(self) -> None:
        domain = self.other_tenant.get_shop_domain()
        other = Client(enforce_csrf_checks=True, HTTP_HOST=domain, HTTP_ORIGIN=f"https://{domain}")
        other.post(self.share_url, {"email": "anne@example.com"}, secure=True)
        self.browser.get(self.share_url, secure=True)
        self.post("/cadeau/doorgeven/onzin/", {"email": "anne@example.com"})
        self.assertFalse(ActivityLog.objects.filter(action__startswith="gift_share").exists())
