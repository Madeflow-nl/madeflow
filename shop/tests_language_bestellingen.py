"""Bestellingenpagina in vier talen (tekstbatches 51T001 en verder)."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone, translation

from accounts.models import CustomerAccount
from accounts.views.shop_self_service import _dagenlijst
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from shop.templatetags.relative_date import relative_label_text


class _BestellingenBasis(TwoTenantTestCase):
    """Ingelogde klant met een bestelling en drie herinneringsdagen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.klant = User.objects.create_user(
            username="klant@example.com", email="klant@example.com", password="Zeer-Geheim-2026"
        )
        self.account = CustomerAccount.objects.create(
            user=self.klant, customer=self.customer, tenant=self.tenant, reminder_days=[0, 2, 4]
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            total_tax=Decimal("0.45"),
        )

    def html(self, language: str) -> str:
        # Een ingelogde klant volgt zijn eigen taalvoorkeur, niet de cookie.
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        client = Client()
        client.force_login(self.klant)
        response = client.get("/account/bestellingen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


@override_settings(ALLOWED_HOSTS=["*"])
class BestellingenTalenTests(_BestellingenBasis):
    def test_kop_welkom_en_herinnering_in_vier_talen(self) -> None:
        verwacht = {
            "nl": (
                "<title>Bestellingen - ",
                ">Mijn bestellingen<",
                # De test haalt witruimte rond tags weg.
                'Herinner me elke<strong x-text="dayName"></strong>om te bestellen',
                "Je ontvangt elke maandag, woensdag en vrijdag een bestelherinnering.",
                ">Uitschrijven<",
            ),
            "en": (
                "<title>Orders - ",
                ">Welcome! 🎉<",
                "You receive an order reminder every Monday, Wednesday and Friday.",
                ">Get started<",
            ),
            "de": (
                ">Meine Bestellungen<",
                "Du bekommst jeden Montag, Mittwoch und Freitag eine Bestellerinnerung.",
                ">Abmelden<",
            ),
            "fr": (
                "Vous recevez un rappel de commande chaque lundi, mercredi et vendredi.",
                'Me rappeler de commander chaque<strong x-text="dayName"></strong>',
            ),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_welkomstvenster_krijgt_weekdagen_in_de_paginataal(self) -> None:
        html = self.html("de")
        gevonden = re.search(r'x-data="welcomeModal\(([^"]*)\)"', html)
        assert gevonden is not None
        dagen = json.loads(gevonden.group(1).replace("&quot;", '"'))
        self.assertEqual(dagen[0], "Montag")
        self.assertEqual(len(dagen), 7)

    def test_herinneringsbanner_met_dag_in_de_paginataal(self) -> None:
        self.account.reminder_days = []
        self.account.save(update_fields=["reminder_days"])
        with patch("accounts.utils.detect_reminder_pattern", return_value=5):
            self.assertIn("We zien dat je vaak op zaterdag bestelt.", self.html("nl"))
            fr = self.html("fr")
        self.assertIn("Nous voyons que vous commandez souvent le samedi.", fr)
        self.assertIn(">Oui, volontiers<", fr)

    def test_opsomming_van_dagen(self) -> None:
        self.assertEqual(_dagenlijst([]), "")
        self.assertEqual(_dagenlijst(["maandag"]), "maandag")
        with translation.override("en"):
            self.assertEqual(_dagenlijst(["Monday", "Friday"]), "Monday and Friday")

    def _extra_orders(self, aantal: int) -> None:
        for _ in range(aantal):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                total_tax=Decimal("0.45"),
            )

    def test_lijstkoppen_en_tellers_in_vier_talen(self) -> None:
        # 51T002: Komend, Eerder, lege lopende staat en tellers met meervoud.
        verwacht = {
            "nl": (">Komend<", ">0 leveringen<", ">Eerder<", ">1 in totaal<", ">Naar de webshop<"),
            "en": (">Coming up<", ">0 deliveries<", ">1 in total<", "You have no current order"),
            "de": (">Demnächst<", ">Früher<", ">1 insgesamt<", ">Zum Webshop<"),
            "fr": (">À venir<", ">0 livraison<", ">1 au total<", "aucune commande en cours."),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_meer_tonen_met_meervoud(self) -> None:
        self._extra_orders(5)
        self.assertIn("Meer tonen (1 oudere bestelling)", self.html("nl"))
        self.assertIn("Mehr anzeigen (1 ältere Bestellung)", self.html("de"))
        self._extra_orders(1)
        self.assertIn("Show more (2 older orders)", self.html("en"))

    def test_eerdere_kaart_regel_en_locatie_in_de_paginataal(self) -> None:
        # 51T004: hele regel met datum en het locatielabel uit de overzichtsservice.
        Order.objects.filter(customer=self.customer).update(
            status="completed", pickup_date=date(2026, 5, 10)
        )
        nl = self.html("nl")
        self.assertIn(">Afgehaald op 10 mei 2026<", nl)
        self.assertIn("Afhaalpunt:<strong>(onbekend)</strong>", nl)
        en = self.html("en")
        self.assertIn(">Collected on 10 May 2026<", en)
        self.assertIn("Collection point:<strong>(unknown)</strong>", en)
        self.assertIn(">Retirée le 10 mai 2026<", self.html("fr"))

    def test_relatief_label_per_taal(self) -> None:
        vandaag = date(2026, 5, 6)
        with translation.override("de"):
            self.assertEqual(relative_label_text(date(2026, 5, 7), vandaag), "morgen")
            self.assertEqual(relative_label_text(date(2026, 5, 9), vandaag), "in 3 Tagen")
        with translation.override("fr"):
            self.assertEqual(relative_label_text(vandaag, vandaag), "aujourd’hui")
            self.assertEqual(relative_label_text(date(2026, 5, 7), vandaag), "demain")

    def test_lege_staat_zonder_bestellingen(self) -> None:
        # 51T003
        Order.objects.filter(customer=self.customer).delete()
        self.assertIn(">Nog geen bestellingen<", self.html("nl"))
        html = self.html("de")
        self.assertIn(">Noch keine Bestellungen<", html)
        self.assertIn(">Sortiment ansehen<", html)

    def test_eerdere_orderkaart_in_vier_talen(self) -> None:
        # 51T003: kaarttekst; het bestelnummer blijft letterlijk.
        nummer = Order.objects.get(customer=self.customer).order_number
        verwacht = {
            "nl": (f">Bestelling {nummer}<", 'title="Bekijk deze bestelling">Bekijken<'),
            "en": (f">Order {nummer}<", 'title="View this order">View<', ">Order again<"),
            "de": (f">Bestellung {nummer}<", ">Erneut bestellen<"),
            "fr": (f">Commande {nummer}<", 'title="Voir cette commande">'),
        }
        for taal, regels in verwacht.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


@override_settings(ALLOWED_HOSTS=["*"])
class LopendeOrderkaartTalenTests(FrozenTimeMixin, _BestellingenBasis):
    """Een lopende bestelling toont "geplaatst <datum>" als hele zin (51T003)."""

    def test_lopende_kaart_geplaatst_in_de_paginataal(self) -> None:
        Order.objects.filter(customer=self.customer).update(
            pickup_date=date(2026, 5, 9),
            order_date=timezone.make_aware(datetime(2026, 5, 6, 9, 0)),
        )
        nummer = Order.objects.get(customer=self.customer).order_number
        self.assertIn(f"Bestelling {nummer} - geplaatst 6 mei", self.html("nl"))
        fr = self.html("fr")
        self.assertIn(f"Commande {nummer} - passée le 6 mai", fr)
        self.assertIn('class="oc-relative">dans 3 jours<', fr)
