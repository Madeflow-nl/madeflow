"""Wachtwoord instellen na een uitnodiging voor de backoffice in vier talen (BO01T007)."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.test import Client, override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.test_base import TwoTenantTestCase

FORMULIER = {
    "nl": (
        "<title>Wachtwoord instellen - ",
        ">Nieuw wachtwoord</label>",
        ">Bevestig wachtwoord</label>",
    ),
    "en": (
        '<html lang="en">',
        "<title>Set password - ",
        ">New password</label>",
        ">Confirm password</label>",
    ),
    "de": ('<html lang="de">', ">Passwort bestätigen</label>"),
    "fr": ('<html lang="fr">', ">Confirmez le mot de passe</label>"),
}
# Bij een link die niet meer werkt vraagt de medewerker zelf een nieuwe aan (NL-5a).
NIEUWE_LINK = {
    "nl": (
        "Deze link werkt niet meer. Een link werkt een uur en maar één keer.",
        ">Nieuwe link aanvragen</a>",
    ),
    "en": (
        "This link no longer works. A link works for one hour and only once.",
        ">Request a new link</a>",
    ),
    "de": (
        "Dieser Link funktioniert nicht mehr. Ein Link ist eine Stunde gültig und nur einmal"
        " verwendbar.",
        ">Neuen Link anfordern</a>",
    ),
    "fr": (
        "Ce lien ne fonctionne plus. Un lien est valable une heure et une seule fois.",
        ">Demander un nouveau lien</a>",
    ),
}
ONGELDIG = {
    "nl": "Deze link werkt niet meer. Een link werkt een uur en maar één keer.",
    "en": "This link no longer works. A link works for one hour and only once.",
    "de": "Dieser Link funktioniert nicht mehr.",
    "fr": "Ce lien ne fonctionne plus.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class WachtwoordInstellenLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def html(self, language: str, token: str) -> str:
        self.user.refresh_from_db()
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        response = client.get(
            f"/account/wachtwoord-instellen/{uid}/{token}/",
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
            follow=True,
        )
        return " ".join(response.content.decode().split())

    def test_formulier_in_vier_talen(self) -> None:
        for taal, regels in FORMULIER.items():
            self.user.refresh_from_db()
            html = self.html(taal, default_token_generator.make_token(self.user))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Wachtwoord instellen", html)
                self.assertNotIn("Bevestig wachtwoord", html)

    def test_ongeldige_link_in_vier_talen(self) -> None:
        for taal, regel in ONGELDIG.items():
            with self.subTest(taal=taal):
                self.assertIn(regel, self.html(taal, "fout-token"))

    def test_ongeldige_link_biedt_een_nieuwe_aanvraag_in_vier_talen(self) -> None:
        for taal, regels in NIEUWE_LINK.items():
            html = self.html(taal, "fout-token")
            with self.subTest(taal=taal):
                self.assertIn('href="/account/wachtwoord-vergeten/"', html)
                self.assertNotIn("eigenaar", html)
                # Eén uitleg, geen tweede melding erboven.
                self.assertNotIn('class="error-list"', html)
                for regel in regels:
                    self.assertIn(regel, html)
