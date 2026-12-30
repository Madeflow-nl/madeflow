"""Scherm Nieuwe bestelling in vier talen (BO04T067 e.v.)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from orders.tests_language_hulp import BestellingTaalTestCase

KLANT = {
    "nl": (
        "(optioneel - voor vaste klanten)",
        "Zoek op naam, email of telefoon...",
        "Klant wissen",
        "E-mail *",
        "Meerdere klanten met deze gegevens",
        "Gebruik deze klant",
    ),
    "en": (
        "(optional - for regular customers)",
        "Search by name, email or phone...",
        "Clear customer",
        "Email *",
        "Several customers with these details",
        "Use this customer",
    ),
    "de": (
        "(optional - für Stammkunden)",
        "Suche nach Name, E-Mail oder Telefon ...",
        "Kunde entfernen",
        "E-Mail *",
        "Mehrere Kunden mit diesen Angaben",
        "Diesen Kunden verwenden",
    ),
    "fr": (
        "(facultatif - pour les clients réguliers)",
        "Rechercher par nom, e-mail ou téléphone...",
        "Effacer le client",
        "E-mail *",
        "Plusieurs clients avec ces informations",
        "Utiliser ce client",
    ),
}
MODAL = {
    "nl": (
        "Niet genoeg productie-capaciteit",
        "Voor <strong>Brood</strong> is er op",
        "nog <strong>2</strong> beschikbaar, en je vraagt er <strong>5</strong>.",
        "De limiet plant je productie; hij verkoopt niet.",
        "Toch doorzetten",
    ),
    "en": (
        "Not enough production capacity",
        "For <strong>Brood</strong> there is still <strong>2</strong> available on",
        "and you are asking for <strong>5</strong>.",
        "The limit plans your production; it does not sell.",
        "Continue anyway",
    ),
    "de": (
        "Nicht genug Produktionskapazität",
        "Für <strong>Brood</strong> sind am",
        "noch <strong>2</strong> verfügbar, und du verlangst <strong>5</strong>.",
        "Das Limit plant deine Produktion; es verkauft nicht.",
        "Trotzdem fortfahren",
    ),
    "fr": (
        "Capacité de production insuffisante",
        "Pour <strong>Brood</strong>, il reste <strong>2</strong> de disponible le",
        "et vous en demandez <strong>5</strong>.",
        "La limite planifie votre production ; elle ne vend pas.",
        "Continuer quand même",
    ),
}
LEVERING = {
    "nl": (
        "Afhaallocatie *",
        "-- Selecteer --",
        "Selecteer eerst een klant met bezorgadres.",
        "Nog geen producten toegevoegd.",
        "Klant wil een factuur ontvangen (na betaling)",
        "Klant geen bevestiging sturen",
        "Bestelling Aanmaken",
        "Bezorgdatum *",
    ),
    "en": (
        "Collection point *",
        "-- Select --",
        "First select a customer with a delivery address.",
        "No products added yet.",
        "Customer wants to receive an invoice (after payment)",
        "Do not send the customer a confirmation",
        "Create order",
        "Delivery date *",
    ),
    "de": (
        "Abholort *",
        "-- Auswählen --",
        "Wähle zuerst einen Kunden mit Lieferadresse.",
        "Noch keine Produkte hinzugefügt.",
        "Kunde möchte eine Rechnung erhalten (nach Zahlung)",
        "Dem Kunden keine Bestätigung senden",
        "Bestellung anlegen",
        "Lieferdatum *",
    ),
    "fr": (
        "Point de retrait *",
        "-- Sélectionner --",
        "Sélectionnez d’abord un client avec une adresse de livraison.",
        "Aucun produit ajouté pour l’instant.",
        "Le client souhaite recevoir une facture (après paiement)",
        "Ne pas envoyer de confirmation au client",
        "Créer la commande",
        "Date de livraison *",
    ),
}
BETAALNU = {
    "nl": "De klant krijgt een bestelbevestiging met een \\u003Cstrong\\u003EBetaal nu\\u003C/strong\\u003E-knop op %(email)s.",
    "en": "The customer receives an order confirmation with a \\u003Cstrong\\u003EPay now\\u003C/strong\\u003E button at %(email)s.",
    "de": "Der Kunde erhält eine Bestellbestätigung mit einer Schaltfläche \\u003Cstrong\\u003EJetzt bezahlen\\u003C/strong\\u003E an %(email)s.",
    "fr": "Le client reçoit une confirmation de commande avec un bouton \\u003Cstrong\\u003EPayer maintenant\\u003C/strong\\u003E à l’adresse %(email)s.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class NieuweBestellingKlantTaalTests(BestellingTaalTestCase):
    def test_klantdeel_per_taal(self) -> None:
        url = reverse("orders:create")
        for taal, regels in KLANT.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Zoek op naam, email of telefoon", html)

    def test_capaciteitsmodal_per_taal(self) -> None:
        probleem = SimpleNamespace(
            product_id=1,
            product_name="Brood",
            fulfilment_date=date(2030, 1, 7),
            available=2,
            requested=5,
        )
        for taal, regels in MODAL.items():
            with translation.override(taal):
                html = " ".join(
                    render_to_string(
                        "orders/partials/_modal_capacity_override_create.html",
                        {"capacity_problems": [probleem]},
                    ).split()
                )
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_leveringsdeel_en_samenvatting_per_taal(self) -> None:
        url = reverse("orders:create")
        for taal, regels in LEVERING.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            with self.subTest(taal=taal, regel="betaalverzoek"):
                self.assertIn(BETAALNU[taal], html.replace("\\u002D", "-"))
            if taal != "nl":
                self.assertNotIn("Nog geen producten toegevoegd.", html)


MELDING = {
    "nl": "Voeg minimaal een product toe.",
    "en": "Add at least one product.",
    "de": "Füge mindestens ein Produkt hinzu.",
    "fr": "Ajoutez au moins un produit.",
}
GEEN_KLANT = {
    "nl": "Selecteer een klant.",
    "en": "Select a customer.",
    "de": "Wähle einen Kunden.",
    "fr": "Sélectionnez un client.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class NieuweBestellingMeldingenTaalTests(BestellingTaalTestCase):
    def _post(self, taal: str, **velden: str) -> str:
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": "[]",
            "payment_method": "not_paid",
        }
        data.update(velden)
        response = self.client_voor(taal).post(reverse("orders:create"), data)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_meldingen_per_taal(self) -> None:
        for taal in MELDING:
            with self.subTest(taal=taal):
                self.assertIn(MELDING[taal], self._post(taal))
                html = self._post(taal, fulfilment_type="pickup")
                self.assertIn(GEEN_KLANT[taal], html)
