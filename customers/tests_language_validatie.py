"""Validatiefouten van klantinstellingen en overige meldingen van klantviews (BO06T044 e.v.)."""

from __future__ import annotations

from typing import cast
from unittest import mock

from django import forms
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from accounts.services.facturatie_mode import _freq_label as freq_label
from accounts.services.overridable import OVERRIDABLE_FIELDS
from customers.tests_language_hulp import KlantTaalTestCase

TALEN = ("nl", "en", "de", "fr")
# (veld, ongeldige waarde, nl, en, de, fr)
FOUTEN = [
    ("fulfilment_mode", "onzin", "Onbekende bezorgmodus.", "Unknown delivery mode.", "Unbekannte Lieferart.", "Mode de livraison inconnu."),
    ("minimum_order_amount", "-1", "Bedrag mag niet negatief zijn.", "Amount cannot be negative.", "Der Betrag darf nicht negativ sein.", "Le montant ne peut pas être négatif."),
    ("small_order_threshold", "abc", "Ongeldig aantal stuks.", "Invalid number of items.", "Ungültige Stückzahl.", "Nombre de pièces invalide."),
    ("small_order_threshold", "5000", "Het aantal stuks moet tussen 1 en 999 liggen.", "The number of items must be between 1 and 999.", "Die Stückzahl muss zwischen 1 und 999 liegen.", "Le nombre de pièces doit être compris entre 1 et 999."),
    ("order_cutoff_days", "abc", "Ongeldig aantal dagen.", "Invalid number of days.", "Ungültige Anzahl Tage.", "Nombre de jours invalide."),
    ("order_cutoff_days", "99", "Besteltijd moet tussen 0 en 7 dagen liggen.", "Order lead time must be between 0 and 7 days.", "Der Bestellvorlauf muss zwischen 0 und 7 Tagen liegen.", "Le délai de commande doit être compris entre 0 et 7 jours."),
    ("invoice_frequency", "onzin", "Onbekende facturatie-frequentie.", "Unknown invoicing frequency.", "Unbekannte Rechnungshäufigkeit.", "Fréquence de facturation inconnue."),
    ("payment_term_days", "", "Betaaltermijn is verplicht.", "Payment term is required.", "Die Zahlungsfrist ist erforderlich.", "Le délai de paiement est obligatoire."),
    ("payment_term_days", "400", "Betaaltermijn moet tussen 1 en 365 dagen zijn.", "Payment term must be between 1 and 365 days.", "Die Zahlungsfrist muss zwischen 1 und 365 Tagen liegen.", "Le délai de paiement doit être compris entre 1 et 365 jours."),
    ("reminder_days", "maandag", "Herinneringsdagen moet een lijst zijn.", "Reminder days must be a list.", "Erinnerungstage müssen eine Liste sein.", "Les jours de rappel doivent former une liste."),
    ("reminder_days", ["9"], "Ongeldige weekdag: 9.", "Invalid weekday: 9.", "Ungültiger Wochentag: 9.", "Jour de la semaine invalide : 9."),
    ("bezorgdag_kiezen", "misschien", "Verwacht ja, nee of leeg.", "Expected yes, no or empty.", "Erwartet wird Ja, Nein oder leer.", "Attendu : oui, non ou vide."),
    ("allows_on_account", "misschien", "Verwacht True of False.", "Expected True or False.", "Erwartet wird True oder False.", "Attendu : True ou False."),
    ("discount_percentage", "-5", "Korting mag niet negatief zijn.", "Discount cannot be negative.", "Der Rabatt darf nicht negativ sein.", "La réduction ne peut pas être négative."),
    ("discount_percentage", "150", "Korting mag niet boven 100% liggen.", "Discount cannot exceed 100%.", "Der Rabatt darf nicht über 100 % liegen.", "La réduction ne peut pas dépasser 100 %."),
    ("next_invoice_date", "", "Volgende factuurdatum is verplicht.", "Next invoice date is required.", "Das nächste Rechnungsdatum ist erforderlich.", "La prochaine date de facturation est obligatoire."),
    ("next_invoice_date", "2001-01-01", "De volgende factuurdatum mag niet in het verleden liggen.", "The next invoice date cannot be in the past.", "Das nächste Rechnungsdatum darf nicht in der Vergangenheit liegen.", "La prochaine date de facturation ne peut pas être dans le passé."),
]  # fmt: skip
GEEN_BESTELLINGEN = {
    "nl": "Geen openstaande bestellingen",
    "en": "No outstanding orders",
    "de": "Keine offenen Bestellungen",
    "fr": "Aucune commande en attente",
}
GEEN_MAIL = {
    "nl": "Klant %s heeft geen e-mailadres om te reactiveren",
    "en": "Customer %s has no email address to reactivate",
    "de": "Kunde %s hat keine E-Mail-Adresse zum Reaktivieren",
    "fr": "Le client %s n’a pas d’adresse e-mail à réactiver",
}
MAILGUN = {
    "nl": "Kon adres niet reactiveren bij Mailgun. Probeer het later opnieuw.",
    "en": "Could not reactivate the address at Mailgun. Try again later.",
    "de": "Die Adresse konnte bei Mailgun nicht reaktiviert werden. Versuche es später noch einmal.",
    "fr": "Impossible de réactiver l’adresse chez Mailgun. Réessayez plus tard.",
}


class InstellingValidatieTests(KlantTaalTestCase):
    def test_validatiefouten_per_taal(self) -> None:
        for veld, waarde, *tekst in FOUTEN:
            for taal, verwacht in zip(TALEN, tekst, strict=True):
                with self.subTest(veld=veld, waarde=waarde, taal=taal), translation.override(taal):
                    with self.assertRaises(ValidationError) as ctx:
                        OVERRIDABLE_FIELDS[veld].validator(waarde)
                    self.assertEqual(ctx.exception.messages, [verwacht])


@override_settings(ALLOWED_HOSTS=["*"])
class KlantViewMeldingenTests(KlantTaalTestCase):
    def test_factuur_zonder_bestellingen_per_taal(self) -> None:
        klant = self.maak_klant()
        url = reverse("customers:customer_generate_invoice", args=[klant.pk])
        for taal in TALEN:
            antwoord = self.client_voor(taal).post(url)
            with self.subTest(taal=taal):
                self.assertEqual(antwoord.status_code, 400)
                self.assertEqual(antwoord.json()["error"], GEEN_BESTELLINGEN[taal])

    def test_adres_reactiveren_per_taal(self) -> None:
        zonder = self.maak_klant(name="Bram Proef", email="")
        met = self.maak_klant(name="Carla Proef", email="carla.proef@example.com")
        for taal in TALEN:
            client = self.client_voor(taal)
            geweigerd = client.post(reverse("customers:api_reactivate_email", args=[zonder.pk]))
            with mock.patch(
                "customers.api.email_actions_views.reactivate_customer_email", return_value=False
            ):
                mislukt = client.post(reverse("customers:api_reactivate_email", args=[met.pk]))
            with self.subTest(taal=taal):
                self.assertEqual(geweigerd.status_code, 400)
                self.assertEqual(geweigerd.json()["detail"], GEEN_MAIL[taal] % zonder.pk)
                self.assertEqual(mislukt.status_code, 502)
                self.assertEqual(mislukt.json()["detail"], MAILGUN[taal])


# De keuzelijsten van de klantinstellingen: (veld, code, nl, en, de, fr).
KEUZES = [
    ("fulfilment_mode", "", "Categorie-instelling", "Customer group setting", "Einstellung der Kundengruppe", "Paramètre du groupe de clients"),
    ("fulfilment_mode", "pickup_only", "Alleen afhalen", "Collection only", "Nur Abholung", "Retrait uniquement"),
    ("fulfilment_mode", "pickup_and_delivery", "Afhalen en bezorgen", "Collection and delivery", "Abholung und Lieferung", "Retrait et livraison"),
    ("invoice_frequency", "manual", "Handmatig", "Manual", "Manuell", "Manuel"),
    ("invoice_frequency", "biweekly", "Tweewekelijks", "Every two weeks", "Alle zwei Wochen", "Toutes les deux semaines"),
    ("reminder_days", "0", "Maandag", "Monday", "Montag", "Lundi"),
    ("reminder_days", "6", "Zondag", "Sunday", "Sonntag", "Dimanche"),
    ("bezorgdag_kiezen", "nee", "Op de post, geen dag", "By post, no day", "Per Post, kein Tag", "Par la poste, sans jour"),
]  # fmt: skip


class InstellingKeuzelijstTests(KlantTaalTestCase):
    def test_keuzelijsten_per_taal(self) -> None:
        for veld, code, *tekst in KEUZES:
            for taal, verwacht in zip(TALEN, tekst, strict=True):
                with self.subTest(veld=veld, code=code, taal=taal), translation.override(taal):
                    veld_spec = cast(forms.ChoiceField, OVERRIDABLE_FIELDS[veld].form_field)
                    keuzes = dict(veld_spec.choices)  # type: ignore[arg-type]
                    self.assertEqual(str(keuzes[code]), verwacht)

    def test_chip_noemt_de_frequentie_in_de_taal(self) -> None:
        with translation.override("de"):
            tekst = freq_label("weekly")
        self.assertEqual(tekst, "Wöchentlich")
        with translation.override("nl"):
            self.assertEqual(freq_label("weekly"), "Wekelijks")
