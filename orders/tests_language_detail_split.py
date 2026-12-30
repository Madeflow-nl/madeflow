"""Splitflow van de bestelling in vier talen (BO04T055 e.v.)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.models import SplitOperationLog
from orders.tests_language_hulp import BestellingTaalTestCase

BANNERS = {
    "nl": (
        "Laatste split operatie mislukt",
        "Foutmelding:",
        "Bekijk split log details",
        "Bestelling is gesplitst in 2 deelorders",
        "Deel 1/2: Order #",
    ),
    "en": (
        "Last split operation failed",
        "Error message:",
        "View split log details",
        "Order has been split into 2 part orders",
        "Part 1/2: Order #",
    ),
    "de": (
        "Letzter Teilungsvorgang fehlgeschlagen",
        "Fehlermeldung:",
        "Details des Teilungsprotokolls anzeigen",
        "Bestellung wurde in 2 Teilbestellungen geteilt",
        "Teil 1/2: Bestellung #",
    ),
    "fr": (
        "Échec de la dernière opération de scission",
        "Message d’erreur :",
        "Voir les détails du journal de scission",
        "La commande a été scindée en 2 sous-commandes",
        "Partie 1/2 : commande n° ",
    ),
}
SUCCESS = {
    "nl": ("Splitsen voltooid", "Er is 1 nieuwe deelorder aangemaakt.", "Sluit melding"),
    "en": ("Order split complete", "1 new part order has been created.", "Close notification"),
    "de": ("Bestellung geteilt", "Es wurde 1 neue Teilbestellung angelegt.", "Meldung schließen"),
    "fr": ("Commande scindée", "1 nouvelle sous-commande a été créée.", "Fermer la notification"),
}

LOGS = {
    "nl": ("Splitslogs", "Operation ID", "Datum/Tijd", "Gebruiker", "Deelorders", "Bekijk details"),
    "en": ("Split logs", "Operation ID", "Date/Time", "User", "Part orders", "View details"),
    "de": (
        "Teilungsprotokolle",
        "Vorgangs-ID",
        "Datum/Uhrzeit",
        "Benutzer",
        "Teilbestellungen",
        "Details anzeigen",
    ),
    "fr": (
        "Journaux de scission",
        "ID de l’opération",
        "Date/Heure",
        "Utilisateur",
        "Sous-commandes",
        "Voir les détails",
    ),
}
LOGSTATUS = {"nl": "Failed", "en": "Failed", "de": "Fehlgeschlagen", "fr": "Échec"}


@override_settings(ALLOWED_HOSTS=["*"])
class SplitMeldingenTaalTests(BestellingTaalTestCase):
    def _gesplitste_bestelling(self) -> int:
        moeder = self.maak_bestelling(order_number="2301", is_split_parent=True)
        for nummer in ("2302", "2303"):
            self.maak_bestelling(order_number=nummer, split_parent=moeder)
        SplitOperationLog.objects.create(
            parent_order=moeder, status="FAILED", response_summary_json={"children": []}
        )
        return moeder.pk

    def test_banners_en_successkaart_per_taal(self) -> None:
        url = reverse("orders:detail", kwargs={"order_id": self._gesplitste_bestelling()})
        for taal in BANNERS:
            html = self.pagina(taal, url)
            for regel in BANNERS[taal] + SUCCESS[taal]:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Laatste split operatie mislukt", html)
                self.assertNotIn("Klik direct op een deelorder", html)

    def test_splitlogs_per_taal(self) -> None:
        pk = self._gesplitste_bestelling()
        url = reverse("orders:detail", kwargs={"order_id": pk})
        for taal in LOGS:
            html = self.pagina(taal, url)
            for regel in LOGS[taal] + (LOGSTATUS[taal],):
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Overzicht van alle split operaties", html)


SPLITMODAL = {
    "nl": (
        "Bestelling splitsen",
        "Nieuwe bestellingen:",
        "Splitsen in %(aantal)s deelorders",
        "Aantal deelorders",
        "Verdeel evenredig",
        "Alle allocaties terug naar 0",
        "Pickup-date verplicht per deel",
        "Totaal per deel",
    ),
    "en": (
        "Split order",
        "New orders:",
        "Split into %(aantal)s part orders",
        "Number of part orders",
        "Distribute evenly",
        "Reset all allocations to 0",
        "Pickup date required per part",
        "Total per part",
    ),
    "de": (
        "Bestellung teilen",
        "Neue Bestellungen:",
        "In %(aantal)s Teilbestellungen teilen",
        "Anzahl Teilbestellungen",
        "Gleichmäßig verteilen",
        "Alle Zuteilungen auf 0 zurücksetzen",
        "Abholdatum pro Teil erforderlich",
        "Summe pro Teil",
    ),
    "fr": (
        "Scinder la commande",
        "Nouvelles commandes :",
        "Scinder en %(aantal)s sous-commandes",
        "Nombre de sous-commandes",
        "Répartir équitablement",
        "Remettre toutes les allocations à 0",
        "Date de retrait obligatoire pour chaque partie",
        "Total par partie",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class SplitModalTaalTests(BestellingTaalTestCase):
    def test_splitmodal_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2310")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in SPLITMODAL.items():
            html = self.pagina(taal, url).replace("\\u002D", "-")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Aantal deelorders", html)
                self.assertNotIn("Totaal per deel", html)


WIZARD = {
    "nl": ("Voortgang van de splits-flow", "1. Datums", "Volgende →", "Rest in moeder-bestelling:"),
    "en": ("Progress of the split flow", "1. Dates", "Next →", "Remaining in parent order:"),
    "de": ("Fortschritt der Teilung", "1. Daten", "Weiter →", "Rest in Ursprungsbestellung:"),
    "fr": (
        "Progression de la scission",
        "1. Dates",
        "Suivant →",
        "Reste dans la commande d’origine :",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class SplitWizardTaalTests(BestellingTaalTestCase):
    def test_wizard_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2311")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in WIZARD.items():
            html = self.pagina(taal, url).replace("\\u002D", "-")
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Voortgang van de splits-flow", html)
