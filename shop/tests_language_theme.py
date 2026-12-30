"""Taalvlaggetje in het websitethema (COMMIT_26C001)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

FLAG_LINK = '<a class="language-flag-link" href="/taal/?next=/" title="Choose language">'


@override_settings(ALLOWED_HOSTS=["*"])
class ThemeLanguageSelectorTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = True
        self.tenant.save(update_fields=["language_pack", "website_theme_enabled"])
        self.other_tenant.website_theme_enabled = True
        self.other_tenant.save(update_fields=["website_theme_enabled"])
        cache.clear()

    def get(self, language: str, host: str = "") -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/", HTTP_HOST=host or self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/thema/base.html")
        return " ".join(response.content.decode().split())

    def test_theme_header_gets_flag_language_and_catalog(self) -> None:
        html = self.get("en")
        self.assertIn('<html lang="en">', html)
        self.assertIn('<meta property="og:locale" content="en_GB">', html)
        scripts = re.findall(r"<script[^>]*>", html)
        self.assertIn("i18n/en.js", scripts[0])
        header = html.split('<header class="site-header"', 1)[1].split("</header>", 1)[0]
        self.assertIn(FLAG_LINK, header)
        self.assertIn('src="/static/img/flags/en.svg" alt="English"', header)
        self.assertEqual(html.count("data-language-selector"), 1)
        self.assertIn('id="language-feedback" role="status"', html)
        self.assertIn("js/webshop/language-selector.js", html)
        # Themakleuren overschrijven het gedeelde vlaggetje: dat kan alleen als thema.css later laadt.
        self.assertLess(
            html.index("webshop/css/components/_language-selector.css"),
            html.index("css/webshop/thema.css"),
        )

    def test_shop_row_header_gets_the_same_flag(self) -> None:
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save(update_fields=["winkel_weergave"])
        cache.clear()
        html = self.get("de")
        self.assertIn('<header class="winkel-kop winkel-kop--taal"', html)
        kop = html.split('<header class="winkel-kop winkel-kop--taal"', 1)[1].split("</header>", 1)[
            0
        ]
        self.assertIn('src="/static/img/flags/de.svg" alt="Deutsch"', kop)

    def test_nl_only_theme_ignores_foreign_cookie_and_shows_no_flag(self) -> None:
        html = self.get("fr", host=self.OTHER_DOMAIN)
        self.assertIn('<html lang="nl">', html)
        self.assertIn('content="nl_NL"', html)
        self.assertIn("i18n/nl.js", html)
        self.assertNotIn("data-language-selector", html)
        self.assertNotIn("language-feedback", html)
        self.assertNotIn("js/webshop/language-selector.js", html)
