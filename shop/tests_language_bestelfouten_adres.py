"""Bestelfouten van de serializer (adres, mand, tijdsblok) in vier talen (tekstbatch 49T031)."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.utils import translation
from rest_framework import serializers

from api.serializers.webshop_order import HUISNUMMER_MIST, OrderCreateSerializer

BRON = Path(settings.BASE_DIR) / "api/serializers/webshop_order.py"
HUISNUMMER = {
    "nl": "Vul alleen het huisnummer in, bijvoorbeeld 12.",
    "en": "Enter only the house number, for example 12.",
    "de": "Gib nur die Hausnummer ein, zum Beispiel 12.",
    "fr": "Indiquez uniquement le numéro, par exemple 12.",
}
TE_LANG = {
    "nl": "Dit adres is te lang.",
    "en": "This address is too long.",
    "de": "Diese Adresse ist zu lang.",
    "fr": "Cette adresse est trop longue.",
}
VERWACHT = {
    HUISNUMMER_MIST: (
        "We’re missing your house number. Please enter it so we can send your parcel.",
        "Uns fehlt deine Hausnummer. Gib sie ein, dann können wir dein Paket verschicken.",
        "Il manque votre numéro de rue. Indiquez-le pour que nous puissions expédier votre colis.",
    ),
    "Optie '%(naam)s' is niet beschikbaar voor jouw prijscategorie.": (
        "Option ‘%(naam)s’ is not available for your price category.",
        "Die Option „%(naam)s“ ist für deine Preiskategorie nicht verfügbar.",
        "L’option « %(naam)s » n’est pas disponible pour votre catégorie de prix.",
    ),
    "Dit tijdsblok is vol. Kies een ander blok.": (
        "This time slot is full. Please choose another one.",
        "Dieses Zeitfenster ist voll. Wähle ein anderes.",
        "Ce créneau est complet. Choisissez-en un autre.",
    ),
}


def _fout(taal: str, functie, *args) -> str:  # type: ignore[no-untyped-def]
    with translation.override(taal):
        try:
            functie(*args)
        except serializers.ValidationError as exc:
            detail = exc.detail
            if isinstance(detail, dict):
                detail = next(iter(detail.values()))
            return str(detail[0] if isinstance(detail, list) else detail)
    raise AssertionError("geen ValidationError")


class BestelfoutenAdresTalenTests(SimpleTestCase):
    def test_huisnummer_en_adres_in_vier_talen_nl_woordelijk(self) -> None:
        serializer = OrderCreateSerializer()
        lang = {"shipping_address_1": "Straat " + "x" * 260, "shipping_house_number": "12"}
        for taal in ("nl", "en", "de", "fr"):
            with self.subTest(taal=taal):
                self.assertEqual(
                    _fout(taal, serializer.validate_shipping_house_number, "12 a"),
                    HUISNUMMER[taal],
                )
                self.assertEqual(
                    _fout(taal, serializer._adres_uit_delen, dict(lang)), TE_LANG[taal]
                )

    def test_catalogus_en_meervoud(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            with translation.override(taal):
                for msgid, vertalingen in VERWACHT.items():
                    with self.subTest(taal=taal, msgid=msgid):
                        self.assertEqual(translation.gettext(msgid), vertalingen[index])
                een = translation.ngettext(
                    "Tekst is te lang. Maximum is %(aantal)s teken.",
                    "Tekst is te lang. Maximum is %(aantal)s tekens.",
                    1,
                )
                self.assertIn("%(aantal)s", een)
        with translation.override("nl"):
            self.assertEqual(
                translation.ngettext(
                    "Tekst is te lang. Maximum is %(aantal)s teken.",
                    "Tekst is te lang. Maximum is %(aantal)s tekens.",
                    40,
                )
                % {"aantal": 40},
                "Tekst is te lang. Maximum is 40 tekens.",
            )

    def test_bron_vertaalt_klantfouten_en_laat_interne_staan(self) -> None:
        py = BRON.read_text(encoding="utf-8")
        self.assertIn("gettext(HUISNUMMER_MIST)", py)
        self.assertIn('gettext("Dit tijdsblok is vol. Kies een ander blok.")', py)
        self.assertNotIn('f"Tekst is te lang', py)
        self.assertNotIn("f\"Optie '", py)
        # Intern (alleen bij een gemanipuleerd verzoek of als API-uitleg): bewust NL/EN.
        self.assertIn('"Dit veld wordt server-side bepaald."', py)
        self.assertIn('"Required for pickup orders."', py)
