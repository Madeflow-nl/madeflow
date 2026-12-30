"""Taalvlaggetje in het backofficegebruikersblok (COMMIT_27)."""

from __future__ import annotations

import re

from django.conf import settings
from django.test import override_settings

from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class BackofficeLanguageUiTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.staff.language_preference = "de"
        self.staff.save(update_fields=["language_preference"])

    def page(self, path: str = "/orders/", host: str = "", client: object = None) -> str:
        response = (client or self.client).get(  # type: ignore[attr-defined]
            path, HTTP_HOST=host or f"backoffice.{self.TENANT_DOMAIN}", secure=True
        )
        self.assertEqual(response.status_code, 200, response.get("Location"))
        return " ".join(response.content.decode().split())

    def test_user_block_shows_flag_of_staff_language_with_plain_post(self) -> None:
        html = self.page()
        self.assertIn('<html lang="de">', html)
        self.assertIn("i18n/de.js", re.findall(r"<script[^>]*>", html)[0])
        block = html.split('class="sidebar-user"', 1)[1].split("</div>", 1)[0]
        self.assertIn('action="/taal/"', block)
        self.assertIn('<a class="language-flag-link" href="/taal/?next=/orders/"', block)
        self.assertIn('src="/static/img/flags/de.svg" alt="Deutsch"', block)
        self.assertIn('class="sidebar-user-logout"', block)
        self.assertIn('id="language-feedback" role="status"', html)
        self.assertIn("js/webshop/language-selector.js", html)
        self.assertEqual(html.count("data-language-selector"), 1)
        # Taakvelden in de backoffice staan ook buiten <form>: de hele backoffice is invoerpagina.
        self.assertEqual(html.count("data-language-input-page"), 1)

    def test_nl_only_tenant_gets_no_flag(self) -> None:
        html = self.page(host=f"backoffice.{self.OTHER_DOMAIN}", client=self.other_client)
        self.assertIn('<html lang="nl">', html)
        self.assertNotIn("data-language-selector", html)
        self.assertNotIn("js/webshop/language-selector.js", html)

    def test_language_page_itself_has_no_flag_echoing_next(self) -> None:
        response = self.client.get(
            "/taal/?next=https://evil.example/",
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
            secure=True,
        )
        self.assertNotContains(response, "data-language-selector", status_code=400)
        self.assertNotContains(response, "evil.example", status_code=400)

    def test_bad_post_from_flag_keeps_language_and_shows_error_page(self) -> None:
        response = self.client.post(
            "/taal/",
            {"language": "xx", "next": "/"},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
            secure=True,
        )
        self.assertEqual(response.status_code, 400)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "de")
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
