"""Inlogpagina van de backoffice in vier talen (tekstbatch BO01T001)."""

from __future__ import annotations

from django.conf import settings
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        '<html lang="nl">',
        "Welkom terug, fijn dat je er bent.",
        ">Naam of e-mail</label>",
        'placeholder="Je naam of e-mail"',
        'placeholder="Voer je wachtwoord in"',
        ">Inloggen</button>",
        ">Wachtwoord vergeten?</a>",
    ),
    "en": (
        '<html lang="en">',
        "Welcome back, good to see you.",
        ">Name or email</label>",
        'placeholder="Your name or email"',
        ">Password</label>",
        'placeholder="Enter your password"',
        ">Log in</button>",
        ">Forgot your password?</a>",
    ),
    "de": (
        '<html lang="de">',
        "Willkommen zurück, schön, dass du da bist.",
        ">Name oder E-Mail</label>",
        'placeholder="Gib dein Passwort ein"',
        ">Anmelden</button>",
    ),
    "fr": (
        '<html lang="fr">',
        "Bon retour, quel plaisir de vous revoir.",
        ">Nom ou e-mail</label>",
        'placeholder="Saisissez votre mot de passe"',
        ">Se connecter</button>",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BackofficeLoginLanguageTests(TwoTenantTestCase):
    def html(self, language: str, pack: str = "nl_en_de_fr") -> str:
        self.tenant.language_pack = pack
        self.tenant.save()
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/login/", HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_vier_talen(self) -> None:
        for taal, regels in REGELS.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for nl in ("Welkom terug", "Naam of e-mail", "Voer je wachtwoord in"):
                    self.assertNotIn(nl, html)

    def test_wachtwoord_vergeten_wijst_naar_de_aanvraagroute(self) -> None:
        for taal in REGELS:
            with self.subTest(taal=taal):
                html = self.html(taal)
                self.assertIn('<a href="/account/wachtwoord-vergeten/">', html)
                self.assertNotIn('href="#"', html)
        # De link komt uit op het aanvraagscherm.
        response = Client().get(
            "/account/wachtwoord-vergeten/", HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}"
        )
        self.assertEqual(response.status_code, 200)

    def test_titel_is_hele_zin_met_ge_escapete_apptitel(self) -> None:
        html = " ".join(self.html("en").split())
        self.assertRegex(html, r"<title>\s*Log in - [^<]+</title>")

    def test_zonder_vrijgave_blijft_de_pagina_nederlands(self) -> None:
        html = self.html("de", pack="nl")
        self.assertIn('<html lang="nl">', html)
        self.assertIn("Welkom terug, fijn dat je er bent.", html)
