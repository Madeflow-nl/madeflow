"""Statusmodals van de bestelling in vier talen (BO04T040 e.v.)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

STATUSMODAL = {
    "nl": (
        "Status wijzigen",
        "Huidige status: <strong>In behandeling</strong>",
        "klant kan komen ophalen",
    ),
    "en": (
        "Change status",
        "Current status: <strong>Processing</strong>",
        "customer can come to collect",
    ),
    "de": (
        "Status ändern",
        "Aktueller Status: <strong>In Bearbeitung</strong>",
        "Kunde kann abholen",
    ),
    "fr": (
        "Modifier le statut",
        "Statut actuel : <strong>En cours de traitement</strong>",
        "le client peut venir retirer",
    ),
}
TERUGZETTEN = {
    "nl": (
        "Terugzetten naar In behandeling?",
        "Reden (optioneel)",
        "Bv. Klant vraagt uitstel naar morgen",
    ),
    "en": (
        "Move back to Processing?",
        "Reason (optional)",
        "E.g. Customer asks to postpone to tomorrow",
    ),
    "de": (
        "Zurück auf In Bearbeitung setzen?",
        "Grund (optional)",
        "z. B. Kunde bittet um Verschiebung auf morgen",
    ),
    "fr": (
        "Remettre en cours de traitement ?",
        "Motif (facultatif)",
        "Par ex. le client demande un report à demain",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class StatusModalsTaalTests(BestellingTaalTestCase):
    def test_statusmodal_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2201")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in STATUSMODAL.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Status wijzigen", html)

    def test_terugzetten_modal_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2202", status="ready_pickup")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in TERUGZETTEN.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


ANNULEREN = {
    "nl": (
        "Bestelling annuleren?",
        "Annuleren bevestigen",
        "Opslaan zonder mail",
        "Weggaan zonder opslaan",
    ),
    "en": ("Cancel order?", "Confirm cancellation", "Save without email", "Leave without saving"),
    "de": (
        "Bestellung stornieren?",
        "Stornierung bestätigen",
        "Speichern ohne Mail",
        "Verlassen ohne Speichern",
    ),
    "fr": (
        "Annuler la commande ?",
        "Confirmer l’annulation",
        "Enregistrer sans e-mail",
        "Quitter sans enregistrer",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class AnnuleerEnOpslaanModalsTaalTests(BestellingTaalTestCase):
    def test_annuleer_opslaan_en_wegga_modals_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2203")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in ANNULEREN.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Bestelling annuleren?", html)
