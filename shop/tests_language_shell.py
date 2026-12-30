"""Vaste teksten van de winkelshell in vier talen (tekstbatches 26T002 en verder)."""

from __future__ import annotations

from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

PATH = "/assortiment/?categorie=brood"
SHELL = {
    "nl": ("Ga naar inhoud", 'aria-label="Menu"', "Mijn bestellingen"),
    "en": ("Skip to content", 'aria-label="Menu"', "My orders"),
    "de": ("Zum Inhalt springen", 'aria-label="Menü"', "Meine Bestellungen"),
    "fr": ("Aller au contenu", 'aria-label="Menu"', "Mes commandes"),
}
DEMO = {
    "nl": ("Ontvang deze mail zelf", ">Emailadres</label>", "Verstuur naar mijn mailbox"),
    "en": ("Get this email yourself", ">Email address</label>", "Send to my inbox"),
    "de": ("Diese E-Mail selbst erhalten", ">E-Mail-Adresse</label>", "An mein Postfach senden"),
    "fr": ("Recevez cet e-mail vous-même", ">Adresse e-mail</label>", "Envoyer dans ma boîte mail"),
}

FOOTER = {
    "nl": (
        "Contact",
        "KvK 12345678",
        "BTW NL001",
        "Informatie",
        ">Privacy<",
        ">Voorwaarden<",
        ">Bestelling herroepen<",
        "Betalen met",
        "Powered by",
    ),
    "en": (
        "Contact",
        "Chamber of Commerce 12345678",
        "VAT NL001",
        "Information",
        ">Privacy<",
        ">Terms<",
        ">Withdraw from an order<",
        "Pay with",
        "Powered by",
    ),
    "de": (
        "Kontakt",
        "Handelsregister 12345678",
        "USt-IdNr. NL001",
        "Informationen",
        ">Datenschutz<",
        ">AGB<",
        ">Bestellung widerrufen<",
        "Bezahlen mit",
        "Powered by",
    ),
    "fr": (
        "Contact",
        "Registre du commerce 12345678",
        "TVA NL001",
        "Informations",
        ">Confidentialité<",
        ">Conditions<",
        ">Se rétracter d’une commande<",
        "Payer avec",
        "Propulsé par",
    ),
}
SENT = {
    "nl": "De mail is onderweg naar",
    "en": "The email is on its way to",
    "de": "Die E-Mail ist unterwegs an",
    "fr": "L’e-mail est en route vers",
}


@override_settings(ALLOWED_HOSTS=["*"])
class ShopShellLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()

    def render(
        self, language: str, client: Client | None = None, host: str = "", path: str = PATH
    ) -> str:
        client = client or Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(
            path, HTTP_HOST=host or self.TENANT_DOMAIN, HTTP_ACCEPT_LANGUAGE=language
        )
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_skip_link_menu_and_my_orders_follow_the_language(self) -> None:
        for language, (skip, menu, orders) in SHELL.items():
            with self.subTest(language=language):
                html = self.render(language, client=self.client)
                self.assertIn(f'<a class="skip-link" href="#main">{skip}</a>', html)
                self.assertIn(menu, html)
                self.assertIn(f'class="mobile-menu-link secondary">{orders}</a>', html)

    def test_demo_capture_is_translated_and_only_for_demo_tenant(self) -> None:
        self.assertNotIn("demo-capture", self.render("en"))
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        cache.clear()
        for language, texts in DEMO.items():
            with self.subTest(language=language):
                html = self.render(language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn(f'{SENT[language]} <strong x-text="email"></strong>', html)
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        raw = client.get(PATH, HTTP_HOST=self.TENANT_DOMAIN).content.decode()
        # Harde spatie vóór het Franse uitroepteken; render() vouwt hem tot gewone spatie.
        self.assertIn("Consultez votre boîte mail !", raw)

    def test_nl_only_tenant_keeps_dutch_shell(self) -> None:
        html = self.render("de", host=self.OTHER_DOMAIN)
        self.assertIn(">Ga naar inhoud</a>", html)
        self.assertNotIn("Zum Inhalt springen", html)

    @mock.patch("pricing.services.bitcoin_configured", return_value=True)
    @mock.patch("orders.services.bedenktijd.toon_herroepen", return_value=True)
    def test_classic_footer_labels_follow_the_language(self, *_: object) -> None:
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL001"
        self.tenant.save(update_fields=["kvk_number", "btw_number"])
        cache.clear()
        for language, texts in FOOTER.items():
            with self.subTest(language=language):
                footer = self.render(language).split('<footer class="footer">')[1]
                for text in texts:
                    self.assertIn(text, footer)

    @mock.patch("orders.services.bedenktijd.toon_herroepen", return_value=True)
    def test_theme_footer_follows_the_language(self, *_: object) -> None:
        from branding.models import BrandKit

        self.tenant.website_theme_enabled = True
        self.tenant.kvk_number = "12345678"
        self.tenant.company_phone = "038 123 4567"
        self.tenant.save(update_fields=["website_theme_enabled", "kvk_number", "company_phone"])
        kit = BrandKit.load(self.tenant)
        kit.keurmerk_orgaan = "Testcontrole"
        kit.keurmerk_nummer = "TC-123"
        kit.keurmerk_code = "XX-BIO-99"
        kit.save()
        cache.clear()
        expected = {
            "nl": (
                "Bestellen",
                "Winkelwagen",
                "Contact",
                "KvK 12345678",
                "Biologisch gecertificeerd, Testcontrole TC-123 (XX-BIO-99)",
                "Voorwaarden",
            ),
            "en": (
                "Ordering",
                "Basket",
                "Contact",
                "Chamber of Commerce 12345678",
                "Certified organic, Testcontrole TC-123 (XX-BIO-99)",
                "Terms",
            ),
            "de": (
                "Bestellen",
                "Warenkorb",
                "Kontakt",
                "Handelsregister 12345678",
                "Bio-zertifiziert, Testcontrole TC-123 (XX-BIO-99)",
                "AGB",
            ),
            "fr": (
                "Commander",
                "Panier",
                "Contact",
                "Registre du commerce 12345678",
                "Certifié bio, Testcontrole TC-123 (XX-BIO-99)",
                "Conditions",
            ),
        }
        for language, texts in expected.items():
            with self.subTest(language=language):
                footer = self.render(language, client=self.client, path="/").split(
                    '<footer class="site-footer">'
                )[1]
                for text in texts:
                    self.assertIn(text, footer)
                self.assertIn(f">{SHELL[language][2]}</a>", footer)

    def test_theme_headers_follow_the_language(self) -> None:
        self.tenant.website_theme_enabled = True
        self.tenant.save(update_fields=["website_theme_enabled"])
        cache.clear()
        expected = {
            "nl": (
                "Default, naar de startpagina",
                "Hoofdmenu",
                ">Bestellen</span>",
                "Naar de inhoud",
            ),
            "en": ("Default, to the home page", "Main menu", ">Order</span>", "Skip to content"),
            "de": (
                "Default, zur Startseite",
                "Hauptmenü",
                ">Bestellen</span>",
                "Zum Inhalt springen",
            ),
            "fr": (
                "Default, vers la page d’accueil",
                "Menu principal",
                ">Commander</span>",
                "Aller au contenu",
            ),
        }
        for language, texts in expected.items():
            with self.subTest(language=language):
                html = self.render(language, path="/")
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn(f'<span class="sr-only">{SHELL[language][1][12:-1]}</span>', html)
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save(update_fields=["winkel_weergave"])
        cache.clear()
        for language, (cart, shelves) in {
            "nl": ("Mandje", "Schappen"),
            "en": ("Basket", "Shelves"),
            "de": ("Warenkorb", "Regale"),
            "fr": ("Panier", "Rayons"),
        }.items():
            with self.subTest(language=language, kop="winkel"):
                html = self.render(language, path="/")
                self.assertIn(f"<span>{cart}</span>", html)
                self.assertIn(f'aria-label="{shelves}"', html)

    def test_banners_follow_the_language(self) -> None:
        from branding.models import BrandKit

        kit = BrandKit.load(self.tenant)
        kit.announcement_active = True
        kit.announcement_text = "Kerststol nu te bestellen"
        kit.announcement_url = "https://testbakkerij.nl/assortiment/"
        kit.whatsapp_number = "31612345678"
        kit.save()
        cache.clear()
        expected = {
            "nl": (
                "functionele cookies voor je winkelwagen.",
                "Meer informatie",
                "Bekijk de actie",
                "Stuur ons een bericht via WhatsApp",
            ),
            "en": (
                "functional cookies for your basket.",
                "More information",
                "View the offer",
                "Send us a message on WhatsApp",
            ),
            "de": (
                "funktionale Cookies für deinen Warenkorb.",
                "Mehr Informationen",
                "Zum Angebot",
                "Schreib uns auf WhatsApp",
            ),
            "fr": (
                "cookies fonctionnels pour votre panier.",
                "En savoir plus",
                "Voir l’offre",
                "Envoyez-nous un message sur WhatsApp",
            ),
        }
        for language, texts in expected.items():
            with self.subTest(language=language):
                html = self.render(language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn("Kerststol nu te bestellen", html)
