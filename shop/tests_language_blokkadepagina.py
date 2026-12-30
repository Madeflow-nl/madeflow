"""Blokkadepagina na te veel inlogpogingen in vier talen (tekstbatch 29T004)."""

from __future__ import annotations

import re
from unittest.mock import patch

from django.conf import settings
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

GEBLOKKEERD = "axes.handlers.proxy.AxesProxyHandler.is_allowed"
MINUTEN = "accounts.views.tokens._axes_cooloff_minutes_remaining"


@override_settings(ALLOWED_HOSTS=["*"])
class BlokkadepaginaTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def pagina(self, language: str, minuten: int) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        with patch(GEBLOKKEERD, return_value=False), patch(MINUTEN, return_value=minuten):
            response = client.post(
                "/account/login/",
                {"email": "x@example.com", "password": "fout"},
                HTTP_HOST=self.TENANT_DOMAIN,
            )
        self.assertEqual(response.status_code, 429)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_blokkade_in_vier_talen_met_enkelvoud_en_meervoud(self) -> None:
        verwacht = {
            ("nl", 1): "Probeer het over<strong>1 minuut</strong>opnieuw.",
            ("nl", 12): "Probeer het over<strong>12 minuten</strong>opnieuw.",
            ("en", 1): "Try again in<strong>1 minute</strong>.",
            ("en", 12): "Try again in<strong>12 minutes</strong>.",
            ("de", 1): "Versuche es in<strong>1 Minute</strong>erneut.",
            ("de", 12): "Versuche es in<strong>12 Minuten</strong>erneut.",
            ("fr", 1): "Réessayez dans<strong>1 minute</strong>.",
            ("fr", 12): "Réessayez dans<strong>12 minutes</strong>.",
        }
        for (taal, minuten), zin in verwacht.items():
            with self.subTest(taal=taal, minuten=minuten):
                self.assertIn(zin, self.pagina(taal, minuten))

    def test_titel_kop_en_links_in_de_paginataal(self) -> None:
        verwacht = {
            "nl": ("Tijdelijk geblokkeerd - ", "Terug naar webshop</a>"),
            "en": ('<h1 class="auth-title">Temporarily blocked</h1>', "Back to the shop</a>"),
            "de": ("Vorübergehend gesperrt - ", "Passwort vergessen</a>"),
            "fr": ("Mot de passe oublié ? Demandez", "Retour à la boutique</a>"),
        }
        for taal, regels in verwacht.items():
            html = self.pagina(taal, 5)
            self.assertNotIn("—", html.split("</title>")[0])
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
