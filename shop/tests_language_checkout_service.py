"""Meldingen van de checkoutservice en het creditcardlogo in vier talen (tekstbatch 49T034)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from django.conf import settings
from django.test import SimpleTestCase
from django.utils import translation

from orders.services.webshop_checkout import (
    CheckoutValidationError,
    _block_winkel_dicht,
    _validate_recurring_checkout,
)

DICHT = {
    "nl": "Deze winkel is nog niet open.",
    "en": "This shop is not open yet.",
    "de": "Dieser Shop ist noch nicht geöffnet.",
    "fr": "Cette boutique n’est pas encore ouverte.",
}
ALLEEN_AFHALEN = {
    "nl": "Alleen een afhaalbestelling kan worden herhaald.",
    "en": "Only a collection order can be repeated.",
    "de": "Nur eine Abholbestellung kann wiederholt werden.",
    "fr": "Seule une commande à retirer peut être répétée.",
}
VERWACHT = {
    "Deze afhaaldatum is niet meer beschikbaar. Kies een andere datum.": (
        "This collection date is no longer available. Please choose another date.",
        "Dieses Abholdatum ist nicht mehr verfügbar. Wähle ein anderes Datum.",
        "Cette date de retrait n’est plus disponible. Choisissez une autre date.",
    ),
    "Betaling kon niet worden gestart. Probeer het later opnieuw.": (
        "The payment could not be started. Please try again later.",
        "Die Zahlung konnte nicht gestartet werden. Versuch es später noch einmal.",
        "Le paiement n’a pas pu être lancé. Veuillez réessayer plus tard.",
    ),
    "Creditcard": ("Credit card", "Kreditkarte", "Carte de crédit"),
}


def _melding(taal: str, functie: Any, **kwargs: Any) -> str:
    with translation.override(taal):
        try:
            functie(**kwargs)
        except CheckoutValidationError as exc:
            return str(exc.args[0])
    raise AssertionError("geen CheckoutValidationError")


class CheckoutServiceTalenTests(SimpleTestCase):
    def test_servicemeldingen_in_vier_talen_nl_woordelijk(self) -> None:
        dicht = SimpleNamespace(winkel_dicht=True)
        for taal in ("nl", "en", "de", "fr"):
            with self.subTest(taal=taal):
                self.assertEqual(
                    _melding(taal, _block_winkel_dicht, tenant=dicht, voorbeeld=False),
                    DICHT[taal],
                )
                self.assertEqual(
                    _melding(
                        taal,
                        _validate_recurring_checkout,
                        tenant=None,
                        fulfilment_type="delivery",
                        recurring_intent={},
                        account=None,
                        order_payment_method="",
                    ),
                    ALLEEN_AFHALEN[taal],
                )

    def test_catalogus_in_vier_talen(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            with translation.override(taal):
                for msgid, vertalingen in VERWACHT.items():
                    with self.subTest(taal=taal, msgid=msgid):
                        self.assertEqual(translation.gettext(msgid), vertalingen[index])

    def test_bron_vertaalt_klantmeldingen(self) -> None:
        bron = (Path(settings.BASE_DIR) / "orders/services/webshop_checkout.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(
            bron.count('_("Betaling kon niet worden gestart. Probeer het later opnieuw.")'), 2
        )
        # Intern (alleen bij een gemanipuleerd verzoek of voor de ontwikkelaar): blijft staan.
        self.assertIn('"Herhaalintentie hoort niet bij dit klantaccount."', bron)
        self.assertIn('"Pickup location not found."', bron)
