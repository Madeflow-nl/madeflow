"""Meldingen van de views achter de bestellijst in vier talen (BO04T023 en verder)."""

from __future__ import annotations

import json

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

BULK = {
    "nl": "Ongeldige actie: 'x'. Kies uit:",
    "en": "Invalid action: 'x'. Choose from:",
    "de": "Ungültige Aktion: 'x'. Wähle aus:",
    "fr": "Action invalide : 'x'. Choisissez parmi :",
}
LEEG = {
    "nl": "Kies eerst een of meer bestellingen.",
    "en": "First choose one or more orders.",
    "de": "Wähle zuerst eine oder mehrere Bestellungen aus.",
    "fr": "Choisissez d’abord une ou plusieurs commandes.",
}
HUISNUMMER = {
    "nl": "Vul alleen het huisnummer in, bijvoorbeeld 12.",
    "en": "Enter only the house number, for example 12.",
    "de": "Gib nur die Hausnummer ein, zum Beispiel 12.",
    "fr": "Indiquez uniquement le numéro, par exemple 12.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class MeldingenTaalTests(BestellingTaalTestCase):
    def test_bulkacties_fout_per_taal(self) -> None:
        for taal, tekst in BULK.items():
            antwoord = self.client_voor(taal).post(
                reverse("orders:bulk_status_api"),
                data=json.dumps({"action": "x", "order_ids": [1]}),
                content_type="application/json",
            )
            self.assertEqual(antwoord.status_code, 400)
            with self.subTest(taal=taal):
                self.assertIn(tekst, antwoord.json()["error"])
            lege_ids = self.client_voor(taal).post(
                reverse("orders:bulk_status_api"),
                data=json.dumps({"action": "klaar", "order_ids": []}),
                content_type="application/json",
            )
            with self.subTest(taal=taal, soort="leeg"):
                self.assertEqual(lege_ids.status_code, 400)
                self.assertIn("order_ids", lege_ids.json()["error"])

    def test_verzendactie_zonder_keuze_per_taal(self) -> None:
        for taal, tekst in LEEG.items():
            antwoord = self.client_voor(taal).post(
                reverse("orders:verzend_actie"),
                {"actie": "ingepakt"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            with self.subTest(taal=taal):
                self.assertEqual(antwoord.status_code, 400)
                self.assertIn(tekst, antwoord.json()["message"])

    def test_adresfout_per_taal(self) -> None:
        order = self.maak_bestelling(shipping_method="postnl")
        for taal, tekst in HUISNUMMER.items():
            antwoord = self.client_voor(taal).post(
                reverse("orders:verzend_adres"),
                {
                    "order": order.pk,
                    "straat": "Dorpsstraat",
                    "huisnummer": "12a b",
                    "postcode": "1234 AB",
                    "plaats": "Teststad",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            with self.subTest(taal=taal):
                self.assertEqual(antwoord.status_code, 400)
                self.assertIn(tekst, antwoord.json()["message"])


GEEN_POST = {
    "nl": "gaat niet per post.",
    "en": "is not shipped by post.",
    "de": "wird nicht per Post verschickt.",
    "fr": "n’est pas expédiée par la poste.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class WeigerredenTaalTests(BestellingTaalTestCase):
    def test_verzonden_melden_zonder_post_per_taal(self) -> None:
        order = self.maak_bestelling()
        for taal, tekst in GEEN_POST.items():
            antwoord = self.client_voor(taal).post(
                reverse("orders:verzend_verzonden"),
                {"order": order.pk},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            with self.subTest(taal=taal):
                self.assertEqual(antwoord.status_code, 400)
                self.assertIn(tekst, antwoord.json()["message"])
