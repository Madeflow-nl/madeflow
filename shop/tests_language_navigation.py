"""Vaste winkelnavigatie in vier talen (COMMIT_26T001, batch 26T001)."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase
from pages.models import Page

PATH = "/assortiment/?categorie=brood"
EXPECTED = {
    "nl": ("Assortiment", "Over ons", "Locaties", "Inloggen", "Uitloggen", "Menu sluiten"),
    "en": ("Products", "About us", "Locations", "Log in", "Log out", "Close menu"),
    "de": ("Sortiment", "Über uns", "Standorte", "Anmelden", "Abmelden", "Menü schließen"),
    "fr": (
        "Produits",
        "À propos",
        "Points de vente",
        "Se connecter",
        "Se déconnecter",
        "Fermer le menu",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ShopNavigationLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        brandkit, _ = BrandKit.objects.get_or_create(tenant=self.tenant)
        brandkit.about_text = "Wij bakken met desem."
        brandkit.save()
        # Standaard maakt een tenant navigatiepagina's; zonder die toont de basis de vaste links.
        Page.objects.filter(tenant__in=[self.tenant, self.other_tenant]).update(show_in_nav=False)
        cache.clear()

    def render(self, language: str, client: Client | None = None, host: str = "") -> str:
        client = client or Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(
            PATH, HTTP_HOST=host or self.TENANT_DOMAIN, HTTP_ACCEPT_LANGUAGE=language
        )
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_guest_gets_fixed_navigation_in_each_language_on_desktop_and_mobile(self) -> None:
        for language, (products, about, places, log_in, _, close) in EXPECTED.items():
            with self.subTest(language=language):
                html = self.render(language)
                self.assertIn(f'<a href="/assortiment/">{products}</a>', html)
                self.assertIn(
                    f'<a href="/assortiment/" class="mobile-menu-link">{products}</a>', html
                )
                self.assertEqual(html.count(f'href="/over-ons/">{about}</a>'), 1)
                self.assertEqual(html.count(f'@click="menuOpen = false">{about}</a>'), 1)
                self.assertEqual(html.count(f">{places}</a>"), 2)
                self.assertEqual(html.count('href="/#locaties"'), 2)
                self.assertIn(f'<span class="login-btn-text">{log_in}</span>', html)
                self.assertIn(f'class="mobile-menu-link secondary">{log_in}</a>', html)
                self.assertIn(f'aria-label="{close}"', html)

    def test_logged_in_user_gets_translated_logout_posts_with_csrf(self) -> None:
        for language, texts in EXPECTED.items():
            with self.subTest(language=language):
                html = self.render(language, client=self.client)
                self.assertEqual(html.count(f">{texts[4]}</button>"), 2)
                self.assertEqual(html.count('action="/account/logout/"'), 2)
                self.assertNotIn(f'<span class="login-btn-text">{texts[3]}</span>', html)
                forms = html.split('action="/account/logout/"')[1:]
                for form in forms:
                    self.assertIn("csrfmiddlewaretoken", form.split("</form>")[0])

    def test_dynamic_pages_replace_fixed_links_and_stay_escaped(self) -> None:
        Page.objects.create(
            tenant=self.tenant, title="<b>Agenda</b>", slug="agenda", show_in_nav=True
        )
        html = self.render("de")
        self.assertEqual(html.count("&lt;b&gt;Agenda&lt;/b&gt;"), 2)
        self.assertNotIn("<b>Agenda</b>", html)
        self.assertNotIn(">Sortiment</a>", html)
        self.assertNotIn('href="/#locaties"', html)
        self.assertNotIn(">Standorte</a>", html)
        self.assertIn('<span class="login-btn-text">Anmelden</span>', html)

    def test_nl_only_tenant_ignores_foreign_language_header(self) -> None:
        html = self.render("fr", host=self.OTHER_DOMAIN)
        self.assertIn('<html lang="nl">', html)
        self.assertIn(">Assortiment</a>", html)
        self.assertIn('aria-label="Menu sluiten"', html)
        self.assertNotIn("Produits", html)
