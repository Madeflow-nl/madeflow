"""Bedankpagina van de cadeau-aanmelding in de paginataal (COMMIT_49T045, 49T046).

Alle staten staan in de markup (de JS toont er één), dus één GET toont ze allemaal. De naam van
de bakkerij blijft letterlijk. NL woordelijk gelijk.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.test import Client

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase

BEVESTIGEN = {
    "nl": (
        "<title> Je aanmelding bij {naam}",
        ">Nog één stap</h1>",
        "Zet JavaScript aan in je browser en open de link uit je mail opnieuw.",
        ">Even geduld</h1>",
        "We bevestigen je aanmelding.",
        ">Dank je wel, je bent aangemeld</h1>",
        "Je cadeaumail met je persoonlijke code is onderweg.",
        ">Nog één klik</h1>",
        "Bevestig dat je af en toe een bericht van {naam} wilt ontvangen. Daarna sturen we je "
        "cadeaubroodje meteen naar je toe.",
        ">Ja, ik meld me aan</button>",
        ">Afmelden kan in iedere mail.</p>",
    ),
    "en": (
        "<title> Your sign-up with {naam}",
        ">One more step</h1>",
        ">Just a moment</h1>",
        ">Thank you, you are signed up</h1>",
        "Confirm that you would like to receive an occasional message from {naam}.",
        ">Yes, sign me up</button>",
        ">You can unsubscribe in any email.</p>",
    ),
    "de": (
        "<title> Deine Anmeldung bei {naam}",
        ">Danke, du bist angemeldet</h1>",
        "Bestätige, dass du ab und zu eine Nachricht von {naam} bekommen möchtest.",
        ">Ja, ich melde mich an</button>",
    ),
    "fr": (
        "<title> Votre inscription chez {naam}",
        ">Merci, vous êtes inscrit</h1>",
        "Confirmez que vous souhaitez recevoir de temps en temps un message de {naam}.",
        ">Oui, je m’inscris</button>",
    ),
}
FOUTEN = {
    "nl": (
        ">Deze link werkt niet meer</h1>",
        "De link is ongeldig of verlopen. Vraag de mail opnieuw aan, dan krijg je een nieuwe link.",
        ">Mail opnieuw aanvragen</a>",
        ">Je had je eerder afgemeld</h1>",
        "Daarom hebben we je niet opnieuw aangemeld en sturen we je geen berichten.",
        ">De cadeaubroodjes zijn op</h1>",
        "Wat jammer, er kwamen net meer aanmeldingen binnen dan we broodjes hadden.",
        'Neem gerust even <a href="mailto:bakker@example.com">contact met ons op</a>, dan kijken we '
        "samen wat we voor je kunnen doen.",
        ">Dat lukte niet</h1>",
        "Er ging iets mis bij het bevestigen. Probeer het nog eens.",
        ">Opnieuw proberen</button>",
    ),
    "en": (
        ">This link no longer works</h1>",
        ">Request the email again</a>",
        ">You had unsubscribed before</h1>",
        ">The gift rolls have all gone</h1>",
        'Feel free to <a href="mailto:bakker@example.com">get in touch with us</a>',
        ">That did not work</h1>",
    ),
    "de": (
        ">Die Geschenkbrötchen sind alle</h1>",
        'Melde dich gern <a href="mailto:bakker@example.com">bei uns</a>',
        ">Das hat nicht geklappt</h1>",
    ),
    "fr": (
        ">Les petits pains cadeaux sont épuisés</h1>",
        'N’hésitez pas à <a href="mailto:bakker@example.com">nous contacter</a>',
        ">Cela n’a pas fonctionné</h1>",
    ),
}
ZONDER_ADRES = {
    "nl": "Neem gerust even contact met ons op, dan kijken we samen wat we voor je kunnen doen.",
    "en": "Feel free to get in touch with us and we will see together what we can do for you.",
    "de": "Melde dich gern bei uns, dann schauen wir gemeinsam, was wir für dich tun können.",
    "fr": "N’hésitez pas à nous contacter, nous verrons ensemble ce que nous pouvons faire pour vous.",
}


class CadeauBedankpaginaTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def pagina(self, taal: str) -> str:
        client = Client(HTTP_HOST=self.tenant.get_shop_domain())
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get("/cadeau/aangemeld/", secure=True)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def controleer(self, teksten: dict[str, tuple[str, ...]]) -> None:
        for taal, regels in teksten.items():
            html = self.pagina(taal)
            for tekst in regels:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst.format(naam=self.tenant.name), html)

    def test_bevestigen_en_klaar(self) -> None:
        self.controleer(BEVESTIGEN)

    def test_fouten_en_vol(self) -> None:
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save()
        self.controleer(FOUTEN)
        self.tenant.notification_email = ""
        self.tenant.save()
        self.controleer({taal: (zin,) for taal, zin in ZONDER_ADRES.items()})
