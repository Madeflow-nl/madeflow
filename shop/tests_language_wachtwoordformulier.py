"""Formulier wachtwoord instellen en activeren in vier talen (tekstbatch 29T006)."""

from __future__ import annotations

import hashlib
import re
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import Client, override_settings
from django.utils import translation

from accounts.password_validators import PwnedPasswordValidator
from accounts.services.consumer_signup import make_signup_token
from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class WachtwoordformulierTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def html(self, language: str, data: dict[str, str] | None = None) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        path = (
            f"/account/activeren/{make_signup_token(self.tenant, 'nieuw@example.com', language)}/"
        )
        if data is None:
            response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        else:
            response = client.post(path, data, HTTP_HOST=self.TENANT_DOMAIN)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_labels_en_placeholders_in_vier_talen(self) -> None:
        verwacht = {
            "nl": ('for="id_first_name">Voornaam<', 'placeholder="Herhaal wachtwoord"'),
            "en": ('for="id_phone">Phone number<', 'placeholder="At least 12 characters"'),
            "de": (
                'for="id_password2">Passwort bestätigen<',
                "x-cloak>Passwörter stimmen nicht überein<",
            ),
            "fr": ('for="id_last_name">Nom<', "x-cloak>Un instant...<"),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_telefoonvoorbeeld_per_taal(self) -> None:
        # 29T012: NL houdt het mobiele voorbeeld, andere talen krijgen de internationale vorm.
        self.assertIn('placeholder="06 12345678"', self.html("nl"))
        for taal in ("en", "de", "fr"):
            with self.subTest(taal=taal):
                html = self.html(taal)
                self.assertIn('placeholder="+31 6 12345678"', html)
                self.assertNotIn('placeholder="06 12345678"', html)

    def test_formulierfouten_in_de_paginataal(self) -> None:
        ongelijk = {"first_name": "Anna", "new_password1": "Zeer-Geheim-2026", "new_password2": "x"}
        self.assertIn('auth-error">Passwords do not match.<', self.html("en", ongelijk))
        leeg = {
            "first_name": " ",
            "new_password1": "Zeer-Geheim-2026",
            "new_password2": "Zeer-Geheim-2026",
        }
        self.assertIn("Saisissez votre prénom.", self.html("fr", leeg))
        kort = {"first_name": "Anna", "new_password1": "kort", "new_password2": "kort"}
        html = self.html("de", kort)
        self.assertIn("Dieses Passwort ist zu kurz.", html)
        self.assertNotIn("Dit wachtwoord is te kort", html)

    @override_settings(PWNED_PASSWORD_CHECK_ENABLED=True)
    def test_datalekmelding_in_de_actieve_taal(self) -> None:
        wachtwoord = "Zeer-Geheim-2026"
        digest = hashlib.sha1(wachtwoord.encode(), usedforsecurity=False).hexdigest().upper()
        antwoord = MagicMock(status_code=200, text=f"{digest[5:]}:3")
        with patch("accounts.password_validators.requests.get", return_value=antwoord):
            with translation.override("fr"), self.assertRaises(ValidationError) as fout:
                PwnedPasswordValidator().validate(wachtwoord)
        self.assertIn("fuite de données connue", fout.exception.messages[0])
