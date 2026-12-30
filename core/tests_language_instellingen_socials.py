"""Instellingen, tabblad Socials in vier talen (BO08T047 e.v.).

Merknamen (Instagram, Facebook, TikTok, WhatsApp) en de voorbeeldlinks blijven zoals ze zijn.
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Social media links<",
        "Link naar je Instagram pagina. Icoon verschijnt in de footer.",
        ">Biologisch keurmerk<",
        ">Controle-instantie<",
        ">Je nummer<",
        ">Code van de instantie<",
        ">Link om na te kijken<",
        "Alleen een https-link. Mag leeg.",
    ),
    "en": (
        ">Social media links<",
        "Link to your Instagram page. The icon appears in the footer.",
        ">Organic certification mark<",
        ">Certification body<",
        ">Your number<",
        ">Code of the body<",
        ">Link to verify<",
        "Only an https link. May be empty.",
    ),
    "de": (
        ">Social-Media-Links<",
        "Link zu deiner Instagram-Seite. Das Symbol erscheint in der Fußzeile.",
        ">Bio-Siegel<",
        ">Kontrollstelle<",
        ">Deine Nummer<",
        ">Code der Stelle<",
        ">Link zum Nachprüfen<",
        "Nur ein https-Link. Darf leer sein.",
    ),
    "fr": (
        ">Liens vers les réseaux sociaux<",
        "Lien vers votre page Instagram. L’icône s’affiche dans le pied de page.",
        ">Label bio<",
        ">Organisme de contrôle<",
        ">Votre numéro<",
        ">Code de l’organisme<",
        ">Lien pour vérifier<",
        "Uniquement un lien https. Peut rester vide.",
    ),
}

WHATSAPP = {
    "nl": "Vul een geldig WhatsApp-nummer in, bijvoorbeeld 06 12345678.",
    "en": "Enter a valid WhatsApp number, for example 06 12345678.",
    "de": "Gib eine gültige WhatsApp-Nummer ein, zum Beispiel 06 12345678.",
    "fr": "Saisissez un numéro WhatsApp valide, par exemple 06 12345678.",
}
HTTPS = {
    "nl": "Alleen een https-link.",
    "en": "Only an https link.",
    "de": "Nur ein https-Link.",
    "fr": "Uniquement un lien https.",
}
CODE = {
    "nl": "Vul ook de code van de controle-instantie in",
    "en": "Please also enter the code of the certification body",
    "de": "Gib auch den Code der Kontrollstelle ein",
    "fr": "Saisissez aussi le code de l’organisme de contrôle",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenSocialsTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "socials"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))

    def test_tab_per_taal(self) -> None:
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Instagram", html, taal)
            if taal != "nl":
                for nl in set(TEKSTEN["nl"]) - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_formulierfouten_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            antwoord = client.post(self.url, {"whatsapp_number": "123"}, follow=True)
            self.assertIn(WHATSAPP[taal], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url, {"keurmerk_link": "http://voorbeeld.nl/bio"}, follow=True
            )
            self.assertIn(HTTPS[taal], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(self.url, {"keurmerk_nummer": "12345"}, follow=True)
            self.assertIn(CODE[taal], self._toast(antwoord.content.decode()), taal)
