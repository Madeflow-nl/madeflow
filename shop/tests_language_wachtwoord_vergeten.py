"""Inlogfouten en "wachtwoord vergeten" in vier talen (tekstbatch 29T003)."""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import TwoTenantTestCase

TURNSTILE = "accounts.views.shop_auth.verify_turnstile"


@override_settings(ALLOWED_HOSTS=["*"])
class InlogfoutenEnWachtwoordVergetenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def client_in(self, language: str) -> Client:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def tekst(self, response: Any) -> str:
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def login(self, language: str, data: dict[str, str], turnstile: bool = True) -> str:
        with patch(TURNSTILE, return_value=turnstile):
            response = self.client_in(language).post(
                "/account/login/", data, HTTP_HOST=self.TENANT_DOMAIN
            )
        return self.tekst(response)

    def test_inlogfouten_in_de_paginataal(self) -> None:
        leeg = {"email": "", "password": ""}
        fout = {"email": "x@example.com", "password": "fout", "cf-turnstile-response": "t"}
        self.assertIn('auth-error">Vul e-mailadres en wachtwoord in.<', self.login("nl", leeg))
        self.assertIn('auth-error">Enter your email address and password.<', self.login("en", leeg))
        self.assertIn('auth-error">Bot-Prüfung fehlgeschlagen.<', self.login("de", fout, False))
        self.assertIn(
            'auth-error">Adresse e-mail ou mot de passe incorrect.<', self.login("fr", fout)
        )

    def test_account_van_andere_tenant_en_geblokkeerd(self) -> None:
        user = User.objects.create_user(username="anna@example.com", password="Geheim-12345!")
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.other_tenant
        )
        data = {
            "email": "anna@example.com",
            "password": "Geheim-12345!",
            "cf-turnstile-response": "t",
        }
        # Zelfde melding als een fout wachtwoord: het formulier verraadt niet of het
        # wachtwoord klopte bij een account van een andere bakkerij (AUTH-01).
        self.assertIn('auth-error">E-Mail-Adresse oder Passwort falsch.<', self.login("de", data))
        CustomerAccount.objects.filter(pk=account.pk).update(tenant=self.tenant, is_active=False)
        self.assertIn('auth-error">Compte temporairement bloqué.<', self.login("fr", data))

    def test_wachtwoord_vergeten_in_vier_talen_met_gelijke_melding(self) -> None:
        verwacht = {
            "nl": ("<title>Wachtwoord vergeten - ", "Verstuur link</span>"),
            "en": (
                "<title>Forgot password - ",
                "Send link</span>",
                'placeholder="you@example.com"',
            ),
            "de": ('<h1 class="auth-title">Passwort vergessen</h1>', "Link senden</span>"),
            "fr": ('<h1 class="auth-title">Mot de passe oublié</h1>', "Retour à la connexion</a>"),
        }
        for taal, regels in verwacht.items():
            html = self.tekst(
                self.client_in(taal).get(
                    "/account/wachtwoord-vergeten/", HTTP_HOST=self.TENANT_DOMAIN
                )
            )
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
        meldingen = set()
        for adres in ("onbekend@example.com", "ook-onbekend@example.com"):
            html = self.tekst(
                self.client_in("de").post(
                    "/account/wachtwoord-vergeten/", {"email": adres}, HTTP_HOST=self.TENANT_DOMAIN
                )
            )
            meldingen.add(re.search(r'auth-success-text">(.*?)<', html).group(1))  # type: ignore[union-attr]
        self.assertEqual(
            meldingen,
            {"Wenn uns diese E-Mail-Adresse bekannt ist, erhältst du eine E-Mail mit Anweisungen."},
        )
