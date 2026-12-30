from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit

from django.test import Client
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from customers.services.newsletter_links import (
    make_mailbox_unsubscribe_url,
    make_unsubscribe_url,
)

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

SCHEDULE = "notifications.services.broadcast_suppression.schedule_broadcast_suppression"


class NewsletterUnsubscribeHttpTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.schedule = self.enterContext(patch(SCHEDULE))
        self.url = urlsplit(make_mailbox_unsubscribe_url(self.tenant, "oud@example.com")).path
        self.browser = Client(
            enforce_csrf_checks=True,
            HTTP_HOST=self.tenant.get_shop_domain(),
            HTTP_ORIGIN=f"https://{self.tenant.get_shop_domain()}",
        )

    def post(self, action: str) -> _MonkeyPatchedWSGIResponse:
        return self.browser.post(
            self.url,
            urlencode(
                {"action": action, "csrfmiddlewaretoken": self.browser.cookies["csrftoken"].value}
            ),
            content_type="application/x-www-form-urlencoded",
            secure=True,
        )

    def status(self) -> str | None:
        consent = NewsletterConsent.objects.filter(
            tenant=self.tenant, email="oud@example.com"
        ).first()
        return None if consent is None else consent.status

    def test_get_is_readonly_dutch_one_button_page_without_checkbox(self) -> None:
        response = self.browser.get(self.url, secure=True)
        self.assertContains(response, "Afmelden voor de nieuwsbrief")
        self.assertContains(response, "Meld mij af")
        self.assertContains(response, "newsletter-unsubscribe-page.js")
        self.assertNotContains(response, 'type="checkbox"')
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIsNone(self.status())
        self.schedule.assert_not_called()

    def test_reader_without_consent_unsubscribes_and_can_resubscribe_with_same_link(
        self,
    ) -> None:
        self.browser.get(self.url, secure=True)
        for _ in range(2):
            self.assertContains(self.post("unsubscribe"), "Je bent afgemeld")
        self.assertEqual(self.status(), "unsubscribed")
        self.assertContains(self.post("resubscribe"), "Je bent weer aangemeld")
        self.assertEqual(self.status(), "confirmed")
        self.assertNotIn("sessionid", self.browser.cookies)

    def test_page_post_without_csrf_or_action_is_refused(self) -> None:
        self.browser.get(self.url, secure=True)
        response = self.browser.post(self.url, {"action": "unsubscribe"}, secure=True)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.post("").status_code, 400)
        self.assertEqual(self.post("resubscribe").status_code, 409)
        self.assertIsNone(self.status())

    def test_rfc8058_one_click_post_without_cookie_unsubscribes(self) -> None:
        mail_client = Client(enforce_csrf_checks=True, HTTP_HOST=self.tenant.get_shop_domain())
        for _ in range(2):
            response = mail_client.post(
                self.url,
                "List-Unsubscribe=One-Click",
                content_type="application/x-www-form-urlencoded",
                secure=True,
            )
            self.assertEqual(response.status_code, 200)
        consent = NewsletterConsent.objects.get(tenant=self.tenant, email="oud@example.com")
        self.assertEqual((consent.status, consent.source), ("unsubscribed", "newsletter-one-click"))
        self.assertEqual(NewsletterConsentEvent.objects.filter(consent=consent).count(), 1)
        self.schedule.assert_called_with(self.tenant, "oud@example.com", suppress=True)
        response = mail_client.post(
            self.url,
            "List-Unsubscribe=Iets&action=resubscribe",
            content_type="application/x-www-form-urlencoded",
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.status(), "unsubscribed")

    def test_invalid_or_foreign_tenant_link_shows_dutch_error(self) -> None:
        response = self.browser.get("/account/mail/afmelden/nieuwsbrief/kapot/", secure=True)
        self.assertContains(response, "Deze afmeldlink is niet geldig", status_code=404)
        self.assertEqual(
            self.browser.get(self.url, HTTP_HOST=self.OTHER_DOMAIN, secure=True).status_code, 404
        )

    def test_old_consent_link_keeps_working(self) -> None:
        consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="reader@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        self.url = urlsplit(make_unsubscribe_url(self.tenant, consent.pk)).path
        self.browser.get(self.url, secure=True)
        self.assertContains(self.post("unsubscribe"), "Je bent afgemeld")
        consent.refresh_from_db()
        self.assertEqual(consent.status, "unsubscribed")
