"""Foutstaat en titels van wachtwoord instellen, uitnodiging en activeren (tekstbatch 29T005)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.test import Client, override_settings
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.models import CustomerAccount
from accounts.services.consumer_invite import make_consumer_invite_token
from accounts.services.consumer_signup import make_signup_token
from core.test_base import TwoTenantTestCase
from orders.models import Order


@override_settings(ALLOWED_HOSTS=["*"])
class WachtwoordInstellenFoutstaatTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def html(self, language: str, path: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_foutstaten_van_drie_ingangen_in_vier_talen(self) -> None:
        user = User.objects.create_user(username="anna@example.com", password="Zeer-Geheim-2026")
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        verwacht = {
            "nl": (
                "/account/wachtwoord-instellen/zz/zz/",
                "Ongeldige link.<",
                "wachtwoord vergeten</a>.",
            ),
            "en": (
                f"/account/wachtwoord-instellen/{uid}/abc-def/",
                "Invalid or expired link.<",
                'Request a new link via<a href="/account/wachtwoord-vergeten/">forgot password</a>.',
            ),
            "de": (
                "/account/aanmaken/ongeldig-token/",
                "Ungültiger oder abgelaufener Link.<",
                "Fordere auf der Bestätigungsseite deiner Bestellung",
            ),
            "fr": (
                "/account/activeren/ongeldig-token/",
                "Lien non valide ou expiré.<",
                "Demander un nouveau lien</a>",
            ),
        }
        for taal, (path, fout, regel) in verwacht.items():
            html = self.html(taal, path)
            with self.subTest(taal=taal):
                self.assertIn(f'auth-error-text">{fout}', html)
                self.assertIn(regel, html)

    def test_uitnodiging_voor_bestaand_account_en_titels(self) -> None:
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        token = make_consumer_invite_token(order)
        html = self.html("de", f"/account/aanmaken/{token}/")
        self.assertIn('<h1 class="auth-title">Konto anlegen</h1>', html)
        self.assertIn("<title>Konto anlegen - ", html)
        signup = make_signup_token(self.tenant, "nieuw@example.com", "fr")
        html = self.html("fr", f"/account/activeren/{signup}/")
        self.assertIn('<h1 class="auth-title">Saisissez vos coordonnées ici</h1>', html)
        self.assertIn('<span x-show="!loading">Créer un compte</span>', html)
        user = User.objects.create_user(username="kees@example.com", password="Zeer-Geheim-2026")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        html = self.html("en", f"/account/aanmaken/{token}/")
        self.assertIn('auth-error-text">An account already exists for this email address.<', html)
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        reset = default_token_generator.make_token(user)
        html = self.html("en", f"/account/wachtwoord-instellen/{uid}/{reset}/")
        self.assertIn("<title>Set password - ", html)
        self.assertIn('<h1 class="auth-title">Set a new password</h1>', html)
        self.assertIn('<span x-show="!loading">Set password</span>', html)
