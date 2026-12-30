"""Pagina "inloglink aanvragen" in vier talen (tekstbatch 29T002)."""

from __future__ import annotations

import re

from django.conf import settings
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

AANVRAGEN = {
    "nl": (
        "<title>Inloglink aanvragen - ",
        '<h1 class="auth-title">Inloglink aanvragen</h1>',
        "Vul je e-mail in voor een inloglink.<br>Geen wachtwoord nodig.",
        "Inloggen met wachtwoord</a>",
    ),
    "en": (
        "<title>Request a login link - ",
        '<h1 class="auth-title">Request a login link</h1>',
        'placeholder="you@example.com"',
        "Log in with password</a>",
    ),
    "de": ('<h1 class="auth-title">Anmeldelink anfordern</h1>', "Anmeldelink zusenden</span>"),
    "fr": ('<h1 class="auth-title">Demander un lien de connexion</h1>',),
}
VERSTUURD = {
    "nl": (
        '<h1 class="auth-title">Kijk in je mailbox</h1>',
        "We hebben je een inloglink gestuurd.<br>Deze link is 15 minuten geldig.",
        "Geen mail, ook niet in je spam?<br>Dan is je e-mailadres niet (meer) bij ons bekend.",
        'Nog geen account?<a href="/account/aanmaken/">Maak er een aan.</a>',
        "Terug naar inloggen</a>",
    ),
    "en": (
        '<h1 class="auth-title">Check your inbox</h1>',
        "This link is valid for 15 minutes.",
        'No account yet?<a href="/account/aanmaken/">Create one.</a>',
        "Back to log in</a>",
    ),
    "de": ("Dieser Link ist 15 Minuten gültig.", "Zurück zur Anmeldung</a>"),
    "fr": (
        "Pas d'e-mail, même dans vos spams ?",
        'Pas encore de compte ?<a href="/account/aanmaken/">Créez-en un.</a>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InloglinkLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.magic_link_enabled = True
        self.tenant.save()

    def html(self, language: str, verstuurd: bool) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        if verstuurd:
            response = client.post(
                "/account/inloglink/",
                {"email": "onbekend@example.com"},
                HTTP_HOST=self.TENANT_DOMAIN,
            )
        else:
            response = client.get("/account/inloglink/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_aanvragen_en_verstuurd_in_vier_talen(self) -> None:
        for verstuurd, regels_per_taal in ((False, AANVRAGEN), (True, VERSTUURD)):
            for taal, regels in regels_per_taal.items():
                html = self.html(taal, verstuurd)
                for regel in regels:
                    with self.subTest(verstuurd=verstuurd, taal=taal, regel=regel):
                        self.assertIn(regel, html)

    def test_geen_nederlands_in_andere_taal(self) -> None:
        html = self.html("en", verstuurd=True)
        for nl in ("Kijk in je mailbox", "Maak er een aan", "Terug naar inloggen"):
            self.assertNotIn(nl, html)

    def test_bakkerijnaam_blijft_ge_escaped(self) -> None:
        self.tenant.name = "Bakker <b>Jan</b>"
        self.tenant.save()
        html = self.html("de", verstuurd=False)
        self.assertIn("<title>Anmeldelink anfordern - Bakker &lt;b&gt;Jan&lt;/b&gt;</title>", html)
