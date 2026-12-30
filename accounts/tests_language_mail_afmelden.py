"""Afmelden per mailsoort in de paginataal (COMMIT_29T014).

Bevestigen, afgemeld en ongeldig als hele zinnen; de mailsoort is een meervoud zonder lidwoord
(context "mailsoort") dat in beide zinnen past. NL woordelijk gelijk.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

from core.test_base import MadeFlowTestCase

BEVESTIG = {
    "nl": (
        "Afmelden voor bakherinneringen?",
        "Andere mails, zoals je orderbevestiging",
        ">Ja, meld me af</button>",
    ),
    "en": (
        "Unsubscribe from baking reminders?",
        "Other emails, such as your order confirmation",
        ">Yes, unsubscribe me</button>",
    ),
    "de": ("Von Backerinnerungen abmelden?", ">Ja, melde mich ab</button>"),
    "fr": ("Se désabonner des rappels de cuisson ?", ">Oui, me désabonner</button>"),
}
AFGEMELD = {
    "nl": (
        '<h1 class="unsub-title">Afgemeld</h1>',
        "Je ontvangt geen reviewverzoeken meer. Je kunt "
        "dit terugzetten via je accountinstellingen.",
        ">Naar de webshop</a>",
    ),
    "en": ("Unsubscribed", "You will no longer receive review requests.", ">To the webshop</a>"),
    "de": ("Abgemeldet", "Du bekommst keine Bewertungsanfragen mehr."),
    "fr": ("Désabonné", "Vous ne recevrez plus de demandes d’avis."),
}
ONGELDIG = {
    "nl": ("Link niet geldig", "Deze link is niet (meer) geldig."),
    "en": ("Link not valid", "This link is not (or no longer) valid."),
    "de": ("Link nicht gültig", "Dieser Link ist nicht (mehr) gültig."),
    "fr": ("Lien non valide", "Ce lien n’est pas (ou plus) valide."),
}


@override_settings(ROOT_URLCONF="shop.urls")
class MailAfmeldenTalenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        self.basis = f"/account/mail/afmelden/{self.customer.email_pref_token}/"

    def controleer(self, taal: str, html: bytes, teksten: tuple[str, ...]) -> None:
        tekst_html = " ".join(html.decode().split()).replace(" ", " ")
        for tekst in teksten:
            with self.subTest(taal=taal, tekst=tekst):
                self.assertIn(tekst, tekst_html)

    def test_bevestigen_afgemeld_en_ongeldig(self) -> None:
        for taal in BEVESTIG:
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            self.controleer(taal, self.client.get(self.basis + "bak/").content, BEVESTIG[taal])
            self.controleer(taal, self.client.post(self.basis + "review/").content, AFGEMELD[taal])
            self.controleer(taal, self.client.get(self.basis + "onzin/").content, ONGELDIG[taal])
