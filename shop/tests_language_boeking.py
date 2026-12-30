"""Boeklink, melding "Een workshop boek je los" en personenkeuze in vier talen (49T037, 49T038)."""

from __future__ import annotations

import gettext
import re
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase
from shop.tests_services_boeklink import SHOP_DOMAIN, _BoekFixture

ONBEKEND = {
    "nl": (
        "<title>Boeken - ",
        ">Deze boeking kan nu niet online</h1>",
        ">Neem contact met ons op, dan kijken we samen naar een datum.</p>",
        ">Bekijk het assortiment</a>",
    ),
    "en": (
        "<title>Book - ",
        ">This booking can’t be made online right now</h1>",
        ">View our products</a>",
    ),
    "de": (">Diese Buchung ist gerade nicht online möglich</h1>", ">Sortiment ansehen</a>"),
    "fr": (">Contactez-nous et nous chercherons une date ensemble.</p>",),
}
MODAL = {
    "nl": ("Een workshop boek je los", 'aria-label="Sluiten"', "Terug naar mijn mandje"),
    "en": ("A workshop is booked separately", 'aria-label="Close"', "Back to my basket"),
    "de": ("Einen Workshop buchst du separat", "Zurück zu meinem Warenkorb"),
    "fr": ("Un atelier se réserve séparément", "Retour à mon panier"),
}
PERSONEN = {
    "nl": ("Met hoeveel personen kom je?", "1 persoon", "2 personen"),
    "en": ("How many people are coming?", "1 person", "2 people"),
    "de": ("Mit wie vielen Personen kommst du?", "1 Person", "2 Personen"),
    "fr": ("Vous venez à combien ?", "1 personne", "2 personnes"),
}


def _plat(html: str) -> str:
    html = " ".join(html.split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


@override_settings(ROOT_URLCONF="shop.urls")
class BoekingDelenTests(SimpleTestCase):
    def test_melding_en_personenkeuze_in_vier_talen(self) -> None:
        for taal in MODAL:
            with self.subTest(taal=taal), translation.override(taal):
                modal = _plat(render_to_string("webshop/includes/_boeking_los_modal.html", {}))
                personen = _plat(render_to_string("webshop/checkout/_boeking_personen.html", {}))
                for tekst in MODAL[taal]:
                    self.assertIn(tekst, modal)
                kop, een, twee = PERSONEN[taal]
                self.assertIn(f">{kop}</p>", personen)
                self.assertIn(f'<p class="fulfilment-name">{een}</p>', personen)
                self.assertIn(f'<p class="fulfilment-name">{twee}</p>', personen)


class BoeklinkTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def test_onbekende_boeking_in_vier_talen(self) -> None:
        for taal, regels in ONBEKEND.items():
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = client.get("/boek/999999/", HTTP_HOST=self.TENANT_DOMAIN)
            html = _plat(response.content.decode())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


@override_settings(ALLOWED_HOSTS=["*"])
class BoeklinkMetBoekingTalenTests(_BoekFixture):
    def test_klaarzetten_in_vier_talen(self) -> None:
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "language_pack"])
        verwacht = {
            "nl": ("Je boeking wordt klaargezet", "Een moment, we openen de afrekenpagina."),
            "en": ("Your booking is being prepared", ">Go to your basket</a>"),
            "de": ("Deine Buchung wird vorbereitet", "Einen Moment, wir öffnen die Kasse."),
            "fr": ("Un instant, nous ouvrons la page de paiement.", ">Voir votre panier</a>"),
        }
        for taal, regels in verwacht.items():
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            response = self.client.get(f"/boek/{self.workshop.pk}/", HTTP_HOST=SHOP_DOMAIN)
            html = _plat(response.content.decode())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


class BoekingLosJsTests(SimpleTestCase):
    """49T038: intro en knoplabel van de melding uit boeking-los.js via de JS-catalogus."""

    VERWACHT = {
        "Mandje legen en boeken": (
            "Empty basket and book",
            "Warenkorb leeren und buchen",
            "Vider le panier et réserver",
        ),
        "Mandje legen en toevoegen": (
            "Empty basket and add",
            "Warenkorb leeren und hinzufügen",
            "Vider le panier et ajouter",
        ),
        "In je mandje zit een workshop. Rond eerst die boeking af, of leeg je mandje om dit "
        "product toe te voegen.": (
            "Your basket contains a workshop. Complete that booking first, or empty your basket "
            "to add this product.",
            "In deinem Warenkorb liegt ein Workshop. Schließ zuerst diese Buchung ab oder leere "
            "deinen Warenkorb, um dieses Produkt hinzuzufügen.",
            "Votre panier contient un atelier. Finalisez d’abord cette réservation, ou videz "
            "votre panier pour ajouter ce produit.",
        ),
    }

    def test_js_catalogus_en_bron(self) -> None:
        bron = (Path(settings.BASE_DIR) / "static/js/webshop/boeking-los.js").read_text("utf-8")
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for msgid, vertalingen in self.VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid[:30]):
                    self.assertIn(f"gettext('{msgid}')", bron)
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
