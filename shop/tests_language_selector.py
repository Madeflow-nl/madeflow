"""Taalbediening en statische catalogus in de webshopbasis (COMMIT_26)."""

from __future__ import annotations

import re

from django.conf import settings
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

PATH_SHOP = "/assortiment/?categorie=brood"


@override_settings(ALLOWED_HOSTS=["*"])
class ShopLanguageSelectorTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def get(self, path: str, language: str = "", host: str = "") -> str:
        client = Client()
        if language:
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=host or self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_released_tenant_gets_flag_in_header_with_plain_post(self) -> None:
        html = self.get("/assortiment/?categorie=brood", "fr")
        self.assertIn('<html lang="fr">', html)
        self.assertIn('<meta property="og:locale" content="fr_FR">', html)
        self.assertEqual(html.count("data-language-selector"), 1)
        self.assertEqual(html.count('action="/taal/"'), 1)
        self.assertIn('name="next" value="/assortiment/?categorie=brood"', html)
        self.assertIn(
            '<option value="fr" lang="fr" data-flag="/static/img/flags/fr.svg" selected>Français</option>',
            html,
        )
        self.assertNotIn("language-submit", html)
        self.assertNotIn("data-language-input-page", html)
        self.assertIn('id="language-feedback" role="status"', html)
        self.assertIn("js/webshop/language-selector.js", html)

    def test_catalog_loads_before_every_other_script(self) -> None:
        html = self.get("/assortiment/?categorie=brood", "de")
        scripts = re.findall(r"<script[^>]*>", html)
        self.assertIn("i18n/de.js", scripts[0])
        self.assertEqual(html.count("i18n/de.js"), 1)

    def test_without_js_the_flag_links_to_language_page_and_select_is_off(self) -> None:
        for path, next_value in (
            ("/bestellen/", "/bestellen/"),
            ("/assortiment/?categorie=brood", "/assortiment/%3Fcategorie%3Dbrood"),
        ):
            with self.subTest(path=path):
                html = self.get(path, "en")
                self.assertIn(
                    f'<a class="language-flag-link" href="/taal/?next={next_value}" '
                    'title="Choose language">',
                    html,
                )
                self.assertEqual(
                    len(re.findall(r'<select[^>]*class="language-choice"[^>]*disabled', html)), 1
                )
        self.assertEqual(self.get("/bestellen/", "en").count("data-language-input-page"), 1)

    def test_nl_only_tenant_ignores_foreign_cookie_and_shows_no_selector(self) -> None:
        html = self.get("/assortiment/?categorie=brood", "fr", host=self.OTHER_DOMAIN)
        self.assertIn('<html lang="nl">', html)
        self.assertIn("i18n/nl.js", html)
        self.assertIn('content="nl_NL"', html)
        self.assertNotIn("data-language-selector", html)
        self.assertNotIn("js/webshop/language-selector.js", html)

    def test_invalid_cookie_falls_back_without_rendering_it(self) -> None:
        html = self.get("/assortiment/?categorie=brood", "xx<script>")
        self.assertIn('<html lang="nl">', html)
        self.assertNotIn("xx<script>", html)
        self.assertIn(
            '<option value="nl" lang="nl" data-flag="/static/img/flags/nl.svg" selected>Nederlands</option>',
            html,
        )

    def test_login_and_closed_shop_catalog_are_not_redirected(self) -> None:
        self.assertIn("i18n/fr.js", self.get("/account/login/", "fr"))
        self.tenant.winkel_dicht = True
        self.tenant.save(update_fields=["winkel_dicht"])
        response = Client().get("/static/i18n/fr.js", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotIn(response.status_code, (301, 302, 503))
        page = Client().get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(page.status_code, 503)

    def test_language_page_has_no_header_selector_echoing_its_next(self) -> None:
        response = Client().get("/taal/?next=https://evil.example/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, "data-language-selector", status_code=400)
        self.assertNotContains(response, "evil.example", status_code=400)

    def test_header_shows_only_the_flag_of_the_request_language(self) -> None:
        html = self.get(PATH_SHOP, "en")
        flag = (
            '<img class="language-flag" src="/static/img/flags/en.svg" alt="English" '
            'width="20" height="14">'
        )
        self.assertEqual(html.count(flag), 1)
        self.assertNotIn("<noscript>", html.split('<footer class="footer">', 1)[1])
        for code in ("nl", "en", "de", "fr"):
            self.assertIn(f'data-flag="/static/img/flags/{code}.svg"', html)
            self.assertTrue((settings.BASE_DIR / f"static/img/flags/{code}.svg").is_file())
        self.assertIn('<header class="header header-met-taal"', html)

    def test_nl_only_tenant_keeps_plain_header_without_flags(self) -> None:
        html = self.get(PATH_SHOP, "fr", host=self.OTHER_DOMAIN)
        self.assertNotIn("language-flag", html)
        self.assertNotIn("header-met-taal", html)
