"""Veldlabels en terugvalmelding van het checkoutantwoord in vier talen (tekstbatch 49T027)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BRON = Path(settings.BASE_DIR) / "static/js/webshop/checkout-submit-result.js"
VERWACHT = {
    "E-mailadres": ("Email address", "E-Mail-Adresse", "Adresse e-mail"),
    "Telefoonnummer": ("Phone number", "Telefonnummer", "Numéro de téléphone"),
    "Bezorgdatum": ("Delivery date", "Lieferdatum", "Date de livraison"),
    "Afhaaldatum": ("Collection date", "Abholdatum", "Date de retrait"),
    "Betaalwijze": ("Payment method", "Zahlungsart", "Moyen de paiement"),
    "Actiecode": ("Promo code", "Aktionscode", "Code promo"),
    "%(veld)s: %(melding)s": (
        "%(veld)s: %(melding)s",
        "%(veld)s: %(melding)s",
        "%(veld)s : %(melding)s",
    ),
    "Er ging iets mis bij het plaatsen van je bestelling": (
        "Something went wrong while placing your order",
        "Beim Aufgeben deiner Bestellung ist etwas schiefgelaufen",
        "Une erreur s’est produite lors de l’envoi de votre commande",
    ),
}
LABELS = (
    "E-mailadres",
    "Naam",
    "Telefoonnummer",
    "Afhaaldatum",
    "Bezorgdatum",
    "Afhaallocatie",
    "Afhaaltijd",
    "Betaalwijze",
    "Winkelwagen",
    "Cadeaucode",
    "Actiecode",
)


def _catalogus(taal: str) -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
    )


class CheckoutVeldlabelsTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen_nl_woordelijk(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = _catalogus(taal)
            for msgid, vertalingen in VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
            for label in LABELS:
                with self.subTest(taal=taal, label=label):
                    self.assertNotEqual(catalogus.gettext(label), label)
        nl = _catalogus("nl")
        for msgid in (*VERWACHT, *LABELS):
            self.assertEqual(nl.gettext(msgid), msgid)

    def test_bron_vertaalt_labels_en_plakt_geen_dubbelepunt(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        for label in LABELS:
            with self.subTest(label=label):
                self.assertIn(f"gettext('{label}')", js)
                self.assertNotIn(f": '{label}'", js)
        self.assertIn("zin(gettext('%(veld)s: %(melding)s')", js)
        self.assertNotIn("+ ': ' +", js)
        self.assertIn("gettext('Er ging iets mis bij het plaatsen van je bestelling')", js)
