"""Meldingen van de cadeaubon aan de kassa in vier talen (CB01T003, CB01T005, CB01T006)."""

from __future__ import annotations

from django.test import SimpleTestCase
from django.utils.translation import gettext, override

from kassa.services.kassa_korting_quote import IS_CADEAUBON
from vouchers.services.redemption import (
    VOUCHER_BLOCKED,
    VOUCHER_BUYS_VOUCHER,
    VOUCHER_EMPTY,
    VOUCHER_EXPIRED,
    VOUCHER_OVER_BALANCE,
    VOUCHER_UNKNOWN,
    VoucherError,
)
from vouchers.services.restore import SOLD_VOUCHER_USED

VAST = {
    VOUCHER_UNKNOWN: {
        "en": "We do not recognise this code. Check the code on the voucher.",
        "de": "Diesen Code kennen wir nicht. Prüfe den Code auf dem Gutschein.",
        "fr": "Nous ne reconnaissons pas ce code. Vérifiez le code sur le bon.",
    },
    VOUCHER_EMPTY: {
        "en": "This voucher is empty.",
        "de": "Dieser Gutschein ist leer.",
        "fr": "Ce bon est vide.",
    },
    VOUCHER_BLOCKED: {
        "en": "This voucher is blocked. Ask the owner.",
        "de": "Dieser Gutschein ist gesperrt. Frag den Inhaber.",
        "fr": "Ce bon est bloqué. Demandez au propriétaire.",
    },
    VOUCHER_BUYS_VOUCHER: {
        "en": "A gift voucher cannot be bought with a gift voucher.",
        "de": "Einen Gutschein kauft man nicht mit einem Gutschein.",
        "fr": "Un bon cadeau ne s’achète pas avec un bon cadeau.",
    },
    IS_CADEAUBON: {
        "en": "This is a gift voucher. Choose Gift voucher when paying.",
        "de": "Das ist ein Gutschein. Wähle beim Bezahlen Gutschein.",
        "fr": "Ceci est un bon cadeau. Choisissez Bon cadeau au moment de payer.",
    },
    SOLD_VOUCHER_USED: {
        "en": "A gift voucher from this sale has already been used. This sale can no longer be reversed.",
        "de": "Ein Gutschein aus diesem Verkauf wurde bereits benutzt. Dieser Verkauf kann nicht mehr rückgängig gemacht werden.",
        "fr": "Un bon cadeau de cette vente a déjà été utilisé. Cette vente ne peut plus être annulée.",
    },
}


class CadeaubonMeldingenTests(SimpleTestCase):
    def test_vaste_meldingen_in_vier_talen(self) -> None:
        for bron, vertalingen in VAST.items():
            with override("nl"):
                self.assertEqual(gettext(bron), bron)
            for taal, tekst in vertalingen.items():
                with self.subTest(taal=taal, bron=bron), override(taal):
                    self.assertEqual(gettext(bron), tekst)

    def test_melding_met_datum_en_bedrag_vult_de_waarde_in_elke_taal_in(self) -> None:
        verwacht = {
            "nl": (
                "Deze bon was geldig tot 3 december 2026.",
                "Op deze bon staat nog € 6,50. Meer kan er niet af.",
            ),
            "en": (
                "This voucher was valid until 3 december 2026.",
                "This voucher still holds € 6,50. No more can be taken off.",
            ),
            "de": (
                "Dieser Gutschein war gültig bis 3 december 2026.",
                "Auf diesem Gutschein sind noch € 6,50. Mehr geht nicht ab.",
            ),
            "fr": (
                "Ce bon était valable jusqu’au 3 december 2026.",
                "Il reste € 6,50 sur ce bon. Impossible d’en retirer davantage.",
            ),
        }
        for taal, (verlopen, saldo) in verwacht.items():
            with self.subTest(taal=taal), override(taal):
                self.assertEqual(
                    str(VoucherError(VOUCHER_EXPIRED, datum="3 december 2026")), verlopen
                )
                self.assertEqual(str(VoucherError(VOUCHER_OVER_BALANCE, saldo="6,50")), saldo)
