"""Aanvraagscherm "wachtwoord vergeten" van de backoffice in vier talen (NL-5a)."""

from __future__ import annotations

from typing import cast
from unittest.mock import patch

from django.conf import settings
from django.http import HttpResponse
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

URL = "/account/wachtwoord-vergeten/"
SERVICE = "accounts.views.backoffice_password_forgot.request_staff_password_link"

FORMULIER = {
    "nl": (
        '<html lang="nl">',
        "<title> Wachtwoord vergeten - ",
        "Wachtwoord vergeten? Vul je e-mailadres in, dan sturen we je een link.",
        ">E-mailadres</label>",
        'placeholder="naam@voorbeeld.nl"',
        ">Stuur mij een link</button>",
        ">Terug naar inloggen</a>",
    ),
    "en": (
        '<html lang="en">',
        "<title> Forgot password - ",
        "Forgot your password? Enter your email address and we will send you a link.",
        ">Email address</label>",
        'placeholder="name@example.com"',
        ">Send me a link</button>",
        ">Back to log in</a>",
    ),
    "de": (
        '<html lang="de">',
        "Passwort vergessen? Gib deine E-Mail-Adresse ein, dann schicken wir dir einen Link.",
        'placeholder="name@beispiel.de"',
        ">Schick mir einen Link</button>",
    ),
    "fr": (
        '<html lang="fr">',
        "Mot de passe oublié ? Saisissez votre adresse e-mail et nous vous enverrons un lien.",
        'placeholder="nom@exemple.fr"',
        ">Envoyez-moi un lien</button>",
    ),
}
VERSTUURD = {
    "nl": (
        "Kijk in je mail.",
        "Als dit adres bij een medewerker hoort, staat er binnen een paar minuten een mail met"
        " een link. De link werkt een uur.",
    ),
    "en": (
        "Check your email.",
        "If this address belongs to a staff member, an email with a link will arrive within a"
        " few minutes. The link works for one hour.",
    ),
    "de": (
        "Schau in dein Postfach.",
        "Wenn diese Adresse zu jemandem aus dem Team gehört, kommt innerhalb weniger Minuten"
        " eine E-Mail mit einem Link. Der Link ist eine Stunde gültig.",
    ),
    "fr": (
        "Consultez votre boîte mail.",
        "Si cette adresse appartient à un collaborateur, un e-mail contenant un lien arrivera"
        " dans quelques minutes. Le lien est valable une heure.",
    ),
}
TE_VAAK = {
    "nl": (
        "Je hebt te vaak een link aangevraagd. Wacht een uur en probeer het dan opnieuw.",
        "Staat er al een mail van ons in je inbox? Die link werkt gewoon nog.",
    ),
    "en": (
        "You have requested a link too often. Wait an hour and then try again.",
        "Is there already an email from us in your inbox? That link still works.",
    ),
    "de": (
        "Du hast zu oft einen Link angefordert. Warte eine Stunde und versuche es dann noch"
        " einmal.",
        "Ist schon eine E-Mail von uns in deinem Postfach? Der Link darin funktioniert weiterhin.",
    ),
    "fr": (
        "Vous avez demandé un lien trop souvent. Attendez une heure, puis réessayez.",
        "Vous avez déjà reçu un e-mail de notre part ? Ce lien fonctionne toujours.",
    ),
}
BEVEILIGING = {
    "nl": "De beveiligingscontrole lukte niet. Probeer het nog een keer.",
    "en": "The security check did not succeed. Please try again.",
    "de": "Die Sicherheitsprüfung hat nicht geklappt. Bitte versuche es noch einmal.",
    "fr": "La vérification de sécurité a échoué. Réessayez.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class StaffPasswordForgotLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"

    def klant(self, taal: str) -> Client:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        return client

    def tekst(self, response: object) -> str:
        return " ".join(cast(HttpResponse, response).content.decode().split())

    def test_formulier_in_vier_talen(self) -> None:
        for taal, regels in FORMULIER.items():
            html = self.tekst(self.klant(taal).get(URL, HTTP_HOST=self.host))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for nl in ("Wachtwoord vergeten", "Stuur mij", "Terug naar inloggen"):
                    self.assertNotIn(nl, html)

    def test_verstuurd_in_vier_talen(self) -> None:
        for taal, regels in VERSTUURD.items():
            with patch(SERVICE):
                response = self.klant(taal).post(
                    URL, {"email": "niemand@example.com"}, HTTP_HOST=self.host
                )
            html = self.tekst(response)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Kijk in je mail", html)

    @override_settings(RATELIMIT_ENABLE=True)
    def test_te_vaak_in_vier_talen(self) -> None:
        for index, (taal, regels) in enumerate(TE_VAAK.items()):
            client = self.klant(taal)
            ip = f"198.51.100.{index + 1}"
            with patch(SERVICE):
                for nummer in range(6):
                    response = client.post(
                        URL,
                        {"email": f"{taal}{nummer}@example.com"},
                        HTTP_HOST=self.host,
                        REMOTE_ADDR=ip,
                    )
            self.assertEqual(cast(HttpResponse, response).status_code, 429)
            html = self.tekst(response)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    @override_settings(TURNSTILE_SECRET_KEY="geheim-voor-de-test")  # noqa: S106
    def test_geweigerde_beveiligingscontrole_in_vier_talen(self) -> None:
        for taal, regel in BEVEILIGING.items():
            with self.subTest(taal=taal), patch(SERVICE) as service:
                response = self.klant(taal).post(
                    URL, {"email": "niemand@example.com"}, HTTP_HOST=self.host
                )
                self.assertEqual(cast(HttpResponse, response).status_code, 403)
                self.assertIn(regel, self.tekst(response))
                service.assert_not_called()
