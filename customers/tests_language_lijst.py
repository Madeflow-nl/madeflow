"""De klantenlijst in vier talen (BO06T001 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

KOP = {
    "nl": (
        "Klanten</h1>",
        "+ Nieuwe klant",
        "Alle klanten",
        "Met webshop-login",
        "Gearchiveerd",
        "Bestellingen bekijken",
        "Gegevens bewerken",
        "Dearchiveren",
        "Verwijderen",
        "Totaal besteed",
        "meest‑minst",
    ),
    "en": (
        "Customers</h1>",
        "+ New customer",
        "All customers",
        "With online shop login",
        "Archived",
        "View orders",
        "Edit details",
        "Unarchive",
        "Delete",
        "Total spent",
        "most‑least",
    ),
    "de": (
        "Kunden</h1>",
        "+ Neuer Kunde",
        "Alle Kunden",
        "Mit Onlineshop-Login",
        "Archiviert",
        "Bestellungen ansehen",
        "Daten bearbeiten",
        "Dearchivieren",
        "Löschen",
        "Gesamt ausgegeben",
        "meiste‑wenigste",
    ),
    "fr": (
        "Clients</h1>",
        "+ Nouveau client",
        "Tous les clients",
        "Avec identifiant de la boutique en ligne",
        "Archivé",
        "Voir les commandes",
        "Modifier les informations",
        "Désarchiver",
        "Supprimer",
        "Total dépensé",
        "plus‑moins",
    ),
}
TABEL = {
    "nl": (
        'data-tooltip="Webshop-account"',
        'data-tooltip="Aantal bestellingen"',
        "Email ongeldig",
        'title="Acties"',
    ),
    "en": (
        'data-tooltip="Online shop account"',
        'data-tooltip="Number of orders"',
        "Email invalid",
        'title="Actions"',
    ),
    "de": (
        'data-tooltip="Onlineshop-Konto"',
        'data-tooltip="Anzahl Bestellungen"',
        "E-Mail ungültig",
        'title="Aktionen"',
    ),
    "fr": (
        'data-tooltip="Compte de la boutique en ligne"',
        'data-tooltip="Nombre de commandes"',
        "E-mail invalide",
        'title="Actions"',
    ),
}


SNELPANEEL = {
    "nl": ("Geen contactgegevens bekend", "Laatste bestellingen", "Zelfde als factuuradres"),
    "en": ("No contact details known", "Latest orders", "Same as billing address"),
    "de": ("Keine Kontaktdaten bekannt", "Letzte Bestellungen", "Wie Rechnungsadresse"),
    "fr": (
        "Aucune coordonnée connue",
        "Dernières commandes",
        "Identique à l’adresse de facturation",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class KlantenlijstKopTests(BestellingTaalTestCase):
    def test_kop_tabs_en_acties_per_taal(self) -> None:
        for taal, regels in KOP.items():
            html = self.pagina(taal, reverse("customers:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in KOP["nl"][1:]:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_tabelkoppen_en_menu_per_taal(self) -> None:
        for taal, regels in TABEL.items():
            html = self.pagina(taal, reverse("customers:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in (
                    'data-tooltip="Webshop-account"',
                    "Aantal bestellingen",
                    ">Email ongeldig<",
                    'data-tooltip="Wijkt af van klantgroep"',
                ):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_snelpaneel_per_taal(self) -> None:
        for taal, regels in SNELPANEEL.items():
            html = self.pagina(taal, reverse("customers:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in SNELPANEEL["nl"] + ("Account actief", "Alle bestellingen"):
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
