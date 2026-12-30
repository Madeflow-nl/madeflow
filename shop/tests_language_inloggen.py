"""Inlogpagina van de webshop in vier talen (tekstbatch 29T001)."""

from __future__ import annotations

import re

from django.conf import settings
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        "<title>Inloggen - ",
        '<h1 class="auth-title">Inloggen</h1>',
        "Vul je e-mail in voor een inloglink.<br>Geen wachtwoord nodig.",
        'placeholder="je@email.nl"',
        "Stuur me een inloglink</button>",
        "<span>of</span>",
        "<summary>Liever inloggen met wachtwoord?</summary>",
        "Inloggen met wachtwoord</span>",
        "Wachtwoord vergeten?</a>",
    ),
    "en": (
        "<title>Log in - ",
        '<h1 class="auth-title">Log in</h1>',
        "Enter your email address to get a login link.<br>No password needed.",
        'placeholder="you@example.com"',
        "Send me a login link</button>",
        "<span>or</span>",
        "<summary>Prefer to log in with a password?</summary>",
        'for="id_password">Password</label>',
        "Forgot your password?</a>",
    ),
    "de": (
        '<h1 class="auth-title">Anmelden</h1>',
        'placeholder="du@beispiel.de"',
        "Anmeldelink zusenden</button>",
        "Mit Passwort anmelden</span>",
    ),
    "fr": (
        '<h1 class="auth-title">Se connecter</h1>',
        "Recevoir un lien de connexion</button>",
        "<summary>Vous préférez un mot de passe ?</summary>",
        "Mot de passe oublié ?</a>",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InloggenLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.magic_link_enabled = True
        self.tenant.save()

    def html(self, language: str, next_url: str = "") -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        path = "/account/login/" + (f"?next={next_url}" if next_url else "")
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_vier_talen(self) -> None:
        for taal, regels in REGELS.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for nl in ("Wachtwoord vergeten?", "Stuur me een inloglink", "je@email.nl"):
                    self.assertNotIn(nl, html)

    def test_zonder_inloglink_alleen_wachtwoordformulier_vertaald(self) -> None:
        self.tenant.magic_link_enabled = False
        self.tenant.save()
        html = self.html("de")
        self.assertIn('<span x-show="!loading">Anmelden</span>', html)
        self.assertIn("Konto erstellen</a>", html)
        self.assertNotIn("Anmeldelink zusenden", html)

    def test_bakkerijnaam_en_next_blijven_ge_escaped(self) -> None:
        self.tenant.name = "Bakker <b>Jan</b>"
        self.tenant.save()
        html = self.html("en", next_url='"><script>x</script>')
        self.assertIn("<title>Log in - Bakker &lt;b&gt;Jan&lt;/b&gt;</title>", html)
        self.assertNotIn("<script>x</script>", html)
