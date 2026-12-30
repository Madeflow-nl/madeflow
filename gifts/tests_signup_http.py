from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlencode

from django.test import Client, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from products.models import Product


class GiftSignupHttpTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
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
        self.host = self.tenant.get_shop_domain()
        self.origin = f"https://{self.host}"
        self.browser = Client(
            enforce_csrf_checks=True, HTTP_HOST=self.host, HTTP_ORIGIN=self.origin
        )
        self.enterContext(
            override_settings(
                GIFT_PUBLIC_CAMPAIGNS={
                    self.host: {
                        "tenant_id": self.tenant.pk,
                        "campaign_id": self.campaign.pk,
                        "origins": [self.origin],
                    }
                }
            )
        )

    def test_fresh_cookie_free_native_form_get_then_post(self) -> None:
        response = self.browser.get("/cadeau/", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, f"berichten van {self.tenant.name}.")
        self.assertNotContains(response, f"berichten van {self.other_tenant.name}.")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("sessionid", self.browser.cookies)
        token = self.browser.cookies["csrftoken"].value
        response = self.browser.post(
            "/cadeau/",
            urlencode(
                {
                    "email": "anne@example.com",
                    "newsletter_requested": "on",
                    "csrfmiddlewaretoken": token,
                }
            ),
            content_type="application/x-www-form-urlencoded",
            secure=True,
        )
        self.assertContains(response, "Kijk in je mail en bevestig je aanmelding.")
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)

    def test_json_bootstrap_and_signup_have_no_personal_identifiers(self) -> None:
        csrf = self.browser.get("/cadeau/csrf/", secure=True)
        response = self.browser.post(
            "/cadeau/aanmelden/",
            {
                "email": "anne@example.com",
                "newsletter_requested": True,
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf.json()["csrf_token"],
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"message"})
        self.assertNotIn("anne@example.com", response.content.decode())

    def test_missing_csrf_and_host_or_origin_mismatch_rejected(self) -> None:
        response = self.browser.post(
            "/cadeau/aanmelden/",
            {"email": "anne@example.com", "newsletter_requested": True},
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        csrf = self.browser.get("/cadeau/csrf/", secure=True).json()["csrf_token"]
        response = self.browser.post(
            "/cadeau/aanmelden/",
            {"email": "anne@example.com", "newsletter_requested": True},
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_ORIGIN="https://foreign.example",
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.browser.get(
                "/cadeau/config/", HTTP_HOST=self.OTHER_DOMAIN, secure=True
            ).status_code,
            403,
        )

    def test_invalid_form_preserves_email_and_shows_field_errors(self) -> None:
        self.browser.get("/cadeau/", secure=True)
        response = self.browser.post(
            "/cadeau/",
            urlencode(
                {
                    "email": "anne@example.com",
                    "csrfmiddlewaretoken": self.browser.cookies["csrftoken"].value,
                }
            ),
            content_type="application/x-www-form-urlencoded",
            secure=True,
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "anne@example.com", status_code=400)
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())

    def test_temporary_backend_error_is_generic_and_keeps_form_input(self) -> None:
        self.browser.get("/cadeau/", secure=True)
        with patch(
            "gifts.views.signup.request_gift_signup", side_effect=RuntimeError("private canary")
        ):
            response = self.browser.post(
                "/cadeau/",
                urlencode(
                    {
                        "email": "anne@example.com",
                        "newsletter_requested": "on",
                        "csrfmiddlewaretoken": self.browser.cookies["csrftoken"].value,
                    }
                ),
                content_type="application/x-www-form-urlencoded",
                secure=True,
            )
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "anne@example.com", status_code=503)
        self.assertNotContains(response, "private canary", status_code=503)
