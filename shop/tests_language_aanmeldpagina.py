"""Aanmeldpagina (account aanmaken) in vier talen (tekstbatch 29T008)."""

from __future__ import annotations

import re
from unittest.mock import patch

from django.conf import settings
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class AanmeldpaginaTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def html(self, language: str, data: dict[str, str] | None = None) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        if data is None:
            response = client.get("/account/aanmaken/", HTTP_HOST=self.TENANT_DOMAIN)
        else:
            response = client.post("/account/aanmaken/", data, HTTP_HOST=self.TENANT_DOMAIN)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_formulier_in_vier_talen(self) -> None:
        verwacht = {
            "nl": (
                "<title>Maak een account aan - ",
                ">Stuur mij de link<",
                "Heb je al een account?",
            ),
            "en": ("<title>Create an account - ", ">Send me the link<", "Already have an account?"),
            "de": ("<title>Konto erstellen - ", ">Link zusenden<", "Schon ein Konto?"),
            "fr": ("<title>Créer un compte - ", ">Recevoir le lien<", "Déjà un compte ?"),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_aanvraagfout_in_de_paginataal(self) -> None:
        verwacht = {
            "nl": "Controleer je e-mailadres en probeer het opnieuw.",
            "en": "Check your email address and try again.",
            "de": "Prüfe deine E-Mail-Adresse und versuche es erneut.",
            "fr": "Vérifiez votre adresse e-mail et réessayez.",
        }
        for taal, fout in verwacht.items():
            with self.subTest(taal=taal):
                self.assertIn(fout, self.html(taal, {"email": "geen-adres"}))

    @patch("accounts.views.shop_signup.send_signup_link")
    @patch("accounts.views.shop_signup.verify_turnstile", return_value=True)
    def test_verzonden_staat_in_de_paginataal(self, _turnstile: object, _send: object) -> None:
        verwacht = {
            "nl": "We hebben je een mail gestuurd aan nieuw@example.com.",
            "en": "We have sent an email to nieuw@example.com.",
            "de": "Wir haben dir eine E-Mail an nieuw@example.com geschickt.",
            "fr": "Nous avons envoyé un e-mail à nieuw@example.com.",
        }
        for taal, zin in verwacht.items():
            with self.subTest(taal=taal):
                self.assertIn(zin, self.html(taal, {"email": "nieuw@example.com"}))
