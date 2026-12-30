"""Herroepen: /herroepen/ in de paginataal (COMMIT_75T001, COMMIT_75T002, COMMIT_75T007).

Uitleg, velden, hint, knoppen, keuzestap en de staten "niets" en "ontvangen" als hele zinnen;
de fout- en wachtteksten van herroepen.js uit de JS-catalogus. NL woordelijk gelijk.
"""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.test import Client

from core.test_base import TwoTenantTestCase

STAPPEN = {
    "nl": (
        "<title> Bestelling herroepen </title>",
        "Zet JavaScript aan om hier te herroepen.",
        "Je mag binnen 14 dagen na ontvangst van je bestelling afzien van de koop",
        ">E-mailadres van je bestelling</label>",
        "Staat in je bevestigingsmail.",
        "data-knop>Verder</button>",
        "Stap 2 van 2",
        "Wat wil je herroepen?",
        "<span>De hele bestelling</span>",
        'Wil je iets kwijt? <span class="field-optional">(niet verplicht)</span>',
        "Je hoeft geen reden te geven.",
        "data-knop>Herroeping bevestigen</button>",
    ),
    "en": (
        "<title> Withdraw from an order </title>",
        "Turn on JavaScript to withdraw here.",
        "You may withdraw from the purchase within 14 days of receiving your order",
        ">Your name</label>",
        ">Email address used for your order</label>",
        ">Order number</label>",
        "You will find it in your confirmation email.",
        "data-knop>Continue</button>",
        "Step 2 of 2",
        "What do you want to withdraw from?",
        "<span>The whole order</span>",
        'Anything you would like to tell us? <span class="field-optional">(optional)</span>',
        "You do not need to give a reason.",
        "data-knop>Confirm withdrawal</button>",
        "data-terug>Back</button>",
    ),
    "de": (
        "Aktiviere JavaScript, um hier zu widerrufen.",
        "Du kannst den Kauf innerhalb von 14 Tagen",
        "Steht in deiner Bestätigungsmail.",
        "data-knop>Weiter</button>",
        "Schritt 2 von 2",
        "Was möchtest du widerrufen?",
        "data-knop>Widerruf bestätigen</button>",
    ),
    "fr": (
        "Activez JavaScript pour vous rétracter ici.",
        "Vous pouvez vous rétracter dans les 14 jours",
        "Il figure dans votre e-mail de confirmation.",
        "data-knop>Continuer</button>",
        "Étape 2 sur 2",
        "De quoi souhaitez-vous vous rétracter ?",
        "(facultatif)",
        "Vous n’avez pas à donner de motif.",
        "data-knop>Confirmer la rétractation</button>",
    ),
}

STATEN = {
    "nl": (
        "Niets meer te herroepen",
        "Producten zonder bedenktijd, zoals levende desem,",
        "Je herroeping is ontvangen",
        "Ontvangen op <strong data-ontvangen></strong>.",
        "Bewaar die mail: hij is je bewijs.",
        "We sturen niets van wat je herroepen hebt en betalen je dat terug.",
        "In de mail staat een link om het retourlabel te betalen.",
        "De bakkerij neemt contact met je op over het terugsturen.",
    ),
    "en": (
        "Nothing left to withdraw from",
        "Products without a cooling-off period, such as live sourdough,",
        "Your withdrawal has been received",
        "Received on <strong data-ontvangen></strong>.",
        "Keep that email: it is your proof.",
        "Your order had not been shipped yet.",
        "The email contains a link to pay for the return label.",
        "The bakery will contact you about sending it back.",
    ),
    "de": (
        "Nichts mehr zu widerrufen",
        "Dein Widerruf ist eingegangen",
        "Eingegangen am <strong data-ontvangen></strong>.",
        "Du bekommst den Kaufpreis zurück, sobald dein Paket bei uns ist.",
    ),
    "fr": (
        "Plus de rétractation possible",
        "Votre rétractation a bien été reçue",
        "Reçue le <strong data-ontvangen></strong>.",
        "La boulangerie vous contactera au sujet du renvoi.",
    ),
}
JS = {
    "Dat lukte niet. Probeer het nog een keer.": (
        "That did not work. Please try again.",
        "Das hat nicht geklappt. Versuch es noch einmal.",
        "Cela n’a pas fonctionné. Veuillez réessayer.",
    ),
    "Te veel pogingen. Probeer het later nog eens.": (
        "Too many attempts. Please try again later.",
        "Zu viele Versuche. Versuch es später noch einmal.",
        "Trop de tentatives. Veuillez réessayer plus tard.",
    ),
    "Even zoeken": ("Looking it up", "Wird gesucht", "Recherche en cours"),
    "Even geduld": ("One moment", "Einen Moment", "Un instant"),
    "Vul je naam, het e-mailadres van je bestelling en het bestelnummer in.": (
        "Enter your name, the email address of your order and the order number.",
        "Gib deinen Namen, die E-Mail-Adresse deiner Bestellung und die Bestellnummer ein.",
        "Indiquez votre nom, l’adresse e-mail de votre commande et le numéro de commande.",
    ),
    "Kies minstens één product om te herroepen.": (
        "Choose at least one product to withdraw.",
        "Wähle mindestens ein Produkt zum Widerrufen.",
        "Choisissez au moins un produit pour lequel vous vous rétractez.",
    ),
    "Aantal %(naam)s": ("Quantity %(naam)s", "Anzahl %(naam)s", "Quantité %(naam)s"),
    "Bestelling %(nummer)s, besteld op %(datum)s.": (
        "Order %(nummer)s, placed on %(datum)s.",
        "Bestellung %(nummer)s, bestellt am %(datum)s.",
        "Commande %(nummer)s, passée le %(datum)s.",
    ),
    "Bestelling %(nummer)s.": (
        "Order %(nummer)s.",
        "Bestellung %(nummer)s.",
        "Commande %(nummer)s.",
    ),
}


class HerroepenTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def pagina(self, taal: str) -> str:
        client = Client(HTTP_HOST=self.TENANT_DOMAIN)
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        resp = client.get("/herroepen/")
        self.assertEqual(resp.status_code, 200)
        return " ".join(resp.content.decode().split())

    def test_stap_een_en_twee(self) -> None:
        for taal, teksten in STAPPEN.items():
            html = self.pagina(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_staten_niets_en_ontvangen(self) -> None:
        for taal, teksten in STATEN.items():
            html = self.pagina(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_js_via_de_catalogus(self) -> None:
        bron = (Path(settings.BASE_DIR) / "static/js/webshop/herroepen.js").read_text("utf-8")
        for oud in ("'Bestelling ' +", "'Aantal ' +", "toLocaleDateString('nl-NL'"):
            self.assertNotIn(oud, bron)
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for msgid, vertalingen in JS.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertIn(f"gettext('{msgid}')", bron)
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
