"""Formulierfouten van Nieuwe bestelling in vier talen (BO04T074, BO04T075)."""

from __future__ import annotations

import json
from typing import Any

from django.utils import translation

from orders.forms import NewCustomerForm, OrderCreateForm
from orders.tests_language_hulp import BestellingTaalTestCase

JSON_FOUT = {
    "nl": "Ongeldig JSON formaat.",
    "en": "Invalid JSON format.",
    "de": "Ungültiges JSON-Format.",
    "fr": "Format JSON invalide.",
}
AANTAL = {
    "nl": "Aantal moet een geheel getal van 1 tot",
    "en": "Quantity must be a whole number from 1 to",
    "de": "Die Menge muss eine ganze Zahl von 1 bis",
    "fr": "La quantité doit être un nombre entier de 1 à",
}
PRODUCT = {
    "nl": "Selecteer een geldig product.",
    "en": "Select a valid product.",
    "de": "Wähle ein gültiges Produkt aus.",
    "fr": "Sélectionnez un produit valide.",
}
BEDRAG = {
    "nl": "Bedrag moet een positief eindig getal zijn.",
    "en": "Amount must be a positive finite number.",
    "de": "Der Betrag muss eine positive endliche Zahl sein.",
    "fr": "Le montant doit être un nombre fini positif.",
}
NAAM = {
    "nl": "Vul een naam in voor de nieuwe klant.",
    "en": "Enter a name for the new customer.",
    "de": "Gib einen Namen für den neuen Kunden ein.",
    "fr": "Saisissez un nom pour le nouveau client.",
}
MAIL = {
    "nl": "Vul een e-mailadres in voor de nieuwe klant.",
    "en": "Enter an email address for the new customer.",
    "de": "Gib eine E-Mail-Adresse für den neuen Kunden ein.",
    "fr": "Saisissez une adresse e-mail pour le nouveau client.",
}
GEEN_MOLLIE = {
    "nl": "Betaalverzoek kan niet: deze bakkerij heeft geen Mollie-koppeling.",
    "en": "Payment request not possible: this bakery has no Mollie connection.",
    "de": "Zahlungsaufforderung nicht möglich: Diese Bäckerei hat keine Mollie-Verbindung.",
    "fr": "Demande de paiement impossible : cette boulangerie n’a pas de connexion Mollie.",
}


class BestellingFormulierTaalTests(BestellingTaalTestCase):
    def _fouten(self, lijnen: str, **extra: Any) -> list[str]:
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "payment_method": "not_paid",
            "order_lines_json": lijnen,
            **extra,
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        form.is_valid()
        return [str(e) for e in form.errors.get("order_lines_json", [])] + [
            str(e) for e in form.non_field_errors()
        ]

    def test_regelfouten_per_taal(self) -> None:
        for taal in JSON_FOUT:
            with self.subTest(taal=taal), translation.override(taal):
                self.assertIn(JSON_FOUT[taal], self._fouten("{kapot"))
                self.assertTrue(
                    any(AANTAL[taal] in f for f in self._fouten(json.dumps([{"product_id": 1}])))
                )
                self.assertIn(PRODUCT[taal], self._fouten(json.dumps([{"quantity": 1}])))
                self.assertIn(
                    BEDRAG[taal], self._fouten(json.dumps([{"quantity": 1, "free_amount": []}]))
                )

    def test_nieuwe_klant_en_betaalverzoek_per_taal(self) -> None:
        for taal in NAAM:
            with self.subTest(taal=taal), translation.override(taal):
                form = NewCustomerForm({}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertEqual([str(e) for e in form.errors["new_customer_name"]], [NAAM[taal]])
                self.assertEqual([str(e) for e in form.errors["new_customer_email"]], [MAIL[taal]])
                self.assertIn(GEEN_MOLLIE[taal], self._fouten("[]", payment_method="mollie"))
