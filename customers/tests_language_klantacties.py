"""Meldingen van de klantacties (lijst-API en kaartacties) in vier talen (BO06T028 en verder)."""

from __future__ import annotations

import json

from django.test import override_settings
from django.urls import reverse

from customers.models import Customer
from customers.tests_language_hulp import KlantTaalTestCase

ARCHIEF = {
    "nl": ("Klant gearchiveerd", "Klant gedearchiveerd"),
    "en": ("Customer archived", "Customer unarchived"),
    "de": ("Kunde archiviert", "Kunde dearchiviert"),
    "fr": ("Client archivé", "Client désarchivé"),
}
CATEGORIE = {
    "nl": "Categorie gewijzigd naar",
    "en": "Category changed to",
    "de": "Kategorie geändert zu",
    "fr": "Catégorie modifiée en",
}
VERWIJDEREN = {
    "nl": "Klant heeft 1 bestelling(en) en kan niet verwijderd worden.",
    "en": "Customer has 1 order(s) and cannot be deleted.",
    "de": "Der Kunde hat 1 Bestellung(en) und kann nicht gelöscht werden.",
    "fr": "Le client a 1 commande(s) et ne peut pas être supprimé.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantActieMeldingenTests(KlantTaalTestCase):
    def test_archiveren_per_taal(self) -> None:
        klant = self.maak_klant()
        for taal, (aan, uit) in ARCHIEF.items():
            client = self.client_voor(taal)
            url = reverse("customers:customer_archive_api", args=[klant.pk])
            with self.subTest(taal=taal):
                self.assertEqual(client.post(url).json()["message"], aan)
                self.assertEqual(client.post(url).json()["message"], uit)

    def test_categorie_en_verwijderen_per_taal(self) -> None:
        klant = self.maak_klant()
        self.maak_bestelling()
        met_orders = Customer.objects.get(email="proef@example.com")
        for taal in ARCHIEF:
            client = self.client_voor(taal)
            antwoord = client.post(
                reverse("customers:customer_set_category_api", args=[klant.pk]),
                data=json.dumps({"price_category_id": self.price_category.pk}),
                content_type="application/json",
            )
            with self.subTest(taal=taal, actie="categorie"):
                self.assertTrue(antwoord.json()["message"].startswith(CATEGORIE[taal]))
            geweigerd = client.post(reverse("customers:customer_delete_api", args=[met_orders.pk]))
            with self.subTest(taal=taal, actie="verwijderen"):
                self.assertEqual(geweigerd.status_code, 409)
                self.assertEqual(geweigerd.json()["message"], VERWIJDEREN[taal])


NOTITIE = {
    "nl": "Notitie opgeslagen",
    "en": "Note saved",
    "de": "Notiz gespeichert",
    "fr": "Note enregistrée",
}
GEEN_ACCOUNT = {
    "nl": "Deze klant heeft geen account.",
    "en": "This customer has no account.",
    "de": "Dieser Kunde hat kein Konto.",
    "fr": "Ce client n’a pas de compte.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantAccountMeldingenTests(KlantTaalTestCase):
    def _melding(self, taal: str, url: str, **data: str) -> str:
        client = self.client_voor(taal)
        client.post(url, data=data)
        antwoord = client.get(reverse("customers:list"))
        return " ".join(str(m) for m in antwoord.context["messages"])

    def test_notitie_en_wachtwoordmail_per_taal(self) -> None:
        klant = self.maak_klant()
        for taal in NOTITIE:
            with self.subTest(taal=taal, actie="notitie"):
                melding = self._melding(
                    taal, reverse("customers:update_note", args=[klant.pk]), note="Proef"
                )
                self.assertIn(NOTITIE[taal], melding)
            with self.subTest(taal=taal, actie="geen account"):
                melding = self._melding(
                    taal, reverse("customers:customer_account_password_reset", args=[klant.pk])
                )
                self.assertIn(GEEN_ACCOUNT[taal], melding)
