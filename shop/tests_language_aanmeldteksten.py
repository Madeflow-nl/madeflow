"""Aanmeldteksten en accountfouten in vier talen (tekstbatch 29T007)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone, translation

from accounts.password_validators import DutchMinimumLengthValidator
from accounts.services.consumer_invite import make_consumer_invite_token
from accounts.services.consumer_signup import make_signup_token
from core.test_base import TwoTenantTestCase
from orders.models import Order


@override_settings(ALLOWED_HOSTS=["*"])
class AanmeldtekstenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.welcome_screen_enabled = True
        self.tenant.save()

    def html(self, language: str, path: str, data: dict[str, str] | None = None) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        if data is None:
            response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        else:
            response = client.post(path, data, HTTP_HOST=self.TENANT_DOMAIN)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_intro_uitleg_en_maandbericht_in_vier_talen(self) -> None:
        # De maandberichttekst is sinds de merge met feature tekst van de bakkerij zelf (BrandKit);
        # de afmeldzin erachter is vaste tekst en volgt de taal.
        verwacht = {
            "nl": (
                "<summary>Wat doen jullie met mijn gegevens?</summary>",
                "Afmelden kan met een klik onderaan elke mail.",
            ),
            "en": (
                "We need these details to reach you",
                "You can unsubscribe with one click at the bottom of every email.",
            ),
            "de": (
                "<summary>Was macht ihr mit meinen Daten?</summary>",
                "Abmelden geht mit einem Klick unten in jeder E-Mail.",
            ),
            "fr": (
                "même nous ne pouvons pas le lire",
                "Désinscription en un clic en bas de chaque e-mail.",
            ),
        }
        for taal, regels in verwacht.items():
            token = make_signup_token(self.tenant, "nieuw@example.com", taal)
            html = self.html(taal, f"/account/activeren/{token}/")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_servicefout_bij_bezet_adres_in_de_paginataal(self) -> None:
        User.objects.create_user(username="klant@example.com", password="Zeer-Geheim-2026")
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        wachtwoord = {"new_password1": "Zeer-Geheim-2026", "new_password2": "Zeer-Geheim-2026"}
        with override_settings(PWNED_PASSWORD_CHECK_ENABLED=False):
            html = self.html(
                "de", f"/account/aanmaken/{make_consumer_invite_token(order)}/", wachtwoord
            )
        self.assertIn(
            'auth-error-text">Es gibt bereits ein Konto mit dieser E-Mail-Adresse.<', html
        )

    def test_helptekst_in_de_actieve_taal(self) -> None:
        validator = DutchMinimumLengthValidator(min_length=12)
        with translation.override("fr"):
            self.assertEqual(
                validator.get_help_text(),
                "Votre mot de passe doit contenir au moins 12 caractères.",
            )
        with translation.override("nl"):
            self.assertEqual(
                validator.get_help_text(), "Je wachtwoord moet minimaal 12 tekens bevatten."
            )
