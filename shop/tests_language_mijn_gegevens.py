"""Mijn gegevens en Instellingen in vier talen (tekstbatches 29T010 en 29T011)."""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class MijnGegevensTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.klant = User.objects.create_user(
            username="klant@example.com", email="klant@example.com", password="Zeer-Geheim-2026"
        )
        self.account = CustomerAccount.objects.create(
            user=self.klant,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            payment_term_days=1,
        )

    def html(self, language: str, data: dict[str, str] | None = None) -> str:
        # Een ingelogde klant volgt zijn eigen taalvoorkeur, niet de cookie.
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        client = Client()
        client.force_login(self.klant)
        if data is None:
            response = client.get("/account/gegevens/", HTTP_HOST=self.TENANT_DOMAIN)
        else:
            response = client.post("/account/gegevens/", data, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_koppen_navigatie_en_betaaltermijn_in_vier_talen(self) -> None:
        verwacht = {
            "nl": (
                "<title>Mijn gegevens - ",
                ">Instellingen<",
                "<dt>Prijscategorie</dt>",
                "<dd>1 dag</dd>",
            ),
            "en": (
                "<title>My details - ",
                ">Settings<",
                "<dt>Price category</dt>",
                "<dd>1 day</dd>",
            ),
            "de": (
                "<title>Meine Daten - ",
                ">Einstellungen<",
                "<dt>Preiskategorie</dt>",
                "<dd>1 Tag</dd>",
            ),
            "fr": (
                "<title>Mes informations - ",
                ">Paramètres<",
                "<dt>Catégorie de prix</dt>",
                "<dd>1 jour</dd>",
            ),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_betaaltermijn_meervoud(self) -> None:
        self.account.payment_term_days = 14
        self.account.save(update_fields=["payment_term_days"])
        self.assertIn("<dd>14 Tage</dd>", self.html("de"))
        self.assertIn("<dd>14 dagen</dd>", self.html("nl"))

    def test_opgeslagen_melding_in_de_klanttaal(self) -> None:
        html = self.html("fr", {"name": "Anna", "phone": ""})
        self.assertIn("Vos informations ont été enregistrées.", html)

    def test_adresblokken_en_knop_in_vier_talen(self) -> None:
        verwacht = {
            "nl": (">Verzendadres<", ">Postcode<", ">Opslaan<"),
            "en": (">Shipping address<", ">Postcode<", ">Save<"),
            "de": (">Lieferadresse<", ">Postleitzahl<", ">Speichern<"),
            "fr": (">Adresse de livraison<", ">Code postal<", ">Enregistrer<"),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_instellingen_met_dagen_uit_de_server_in_vier_talen(self) -> None:
        verwacht = {
            "nl": ("<title> Instellingen - ", "bestelherinnering ontvangen?", "&quot;Ma&quot;"),
            "en": ("<title> Settings - ", "an order reminder?", "&quot;Mo&quot;"),
            "de": ("<title> Einstellungen - ", "Bestellerinnerung bekommen?", "&quot;Mo&quot;"),
            "fr": ("<title> Paramètres - ", "rappel de commande ?", "&quot;Lu&quot;"),
        }
        for taal, regels in verwacht.items():
            self.customer.language_preference = taal
            self.customer.save(update_fields=["language_preference"])
            client = Client()
            client.force_login(self.klant)
            response = client.get("/account/instellingen/", HTTP_HOST=self.TENANT_DOMAIN)
            html = " ".join(response.content.decode().split())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
