"""Welkomstscherm na het aanmaken van een account in vier talen (tekstbatch 29T009)."""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class WelkomstschermTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.welcome_screen_enabled = True
        self.tenant.save()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.klant = User.objects.create_user(
            username="klant@example.com", email="klant@example.com", password="Zeer-Geheim-2026"
        )
        CustomerAccount.objects.create(user=self.klant, customer=self.customer, tenant=self.tenant)

    def html(self, language: str) -> str:
        # Een ingelogde klant volgt zijn eigen taalvoorkeur, niet de cookie.
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        client = Client()
        client.force_login(self.klant)
        response = client.get("/account/welkom/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_stappen_groet_en_dagen_in_vier_talen(self) -> None:
        # Groet, bestelkop en besteluitleg zijn sinds de merge met feature tekst van de bakkerij
        # zelf (BrandKit, welkomstscherm); die volgen de vertaling per bakkerij, niet de catalogus.
        verwacht = {
            "nl": (
                "<title>Welkom - ",
                "Hoi,",
                ">Ma<",
                ">Direct bestellen<",
            ),
            "en": ("<title>Welcome - ", "Hi,", ">Mo<", ">Order now<"),
            "de": (
                "<title>Willkommen - ",
                "Hallo,",
                ">Mo<",
                ">Jetzt bestellen<",
            ),
            "fr": (
                "<title>Bienvenue - ",
                "Bonjour,",
                ">Lu<",
                ">Commander maintenant<",
            ),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_groet_met_voornaam_blijft_een_hele_zin(self) -> None:
        self.klant.first_name = "Anna"
        self.klant.save(update_fields=["first_name"])
        self.assertIn("Hallo Anna,", self.html("de"))
        self.assertIn("Hoi Anna,", self.html("nl"))
