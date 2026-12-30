"""De bestellijst in vier talen (BO04T001 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

KOP = {
    "nl": (
        "Bestellingen</h1>",
        "+ Nieuwe bestelling",
        ">Deze maand<",
        "Geen vervoerder gekoppeld.",
    ),
    "en": (
        "Orders</h1>",
        "+ New order",
        ">This month<",
        "No carrier connected.",
        "orders are still on ready",
    ),
    "de": ("Bestellungen</h1>", "+ Neue Bestellung", ">Diesen Monat<", "Kein Versanddienstleister"),
    "fr": ("Commandes</h1>", "+ Nouvelle commande", ">Ce mois-ci<", "Aucun transporteur connecté."),
}
ALLEEN_NL = ("+ Nieuwe bestelling", "Deze maand", "Geen vervoerder", "Overzicht<", ">t/m<")


@override_settings(ALLOWED_HOSTS=["*"])
class LijstKopTests(BestellingTaalTestCase):
    def test_kop_en_periode_per_taal(self) -> None:
        self.maak_bestelling(shipping_method="postnl")
        for taal, regels in KOP.items():
            html = self.pagina(taal, reverse("orders:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


FILTER = {
    "nl": (
        'placeholder="Zoek in alle bestellingen..."',
        "Sorteer op",
        "kies er één",
        "Alleen per post",
        ">Wissen<",
    ),
    "en": ('placeholder="Search all orders..."', "Sort by", "pick one", "By post only", ">Clear<"),
    "de": (
        'placeholder="In allen Bestellungen suchen..."',
        "Sortieren nach",
        "wähle eine",
        "Nur per Post",
        ">Zurücksetzen<",
    ),
    "fr": (
        'placeholder="Rechercher dans toutes les commandes..."',
        "Trier par",
        "choisissez-en une",
        "Uniquement par la poste",
        ">Effacer<",
    ),
}
FILTER_ALLEEN_NL = (
    "Zoeken",
    "Sorteer op",
    "kies er één",
    "Alleen per post",
    "Filteren en sorteren",
)


@override_settings(ALLOWED_HOSTS=["*"])
class LijstFilterTests(BestellingTaalTestCase):
    def test_zoek_en_filterpaneel_per_taal(self) -> None:
        self.maak_bestelling(shipping_method="postnl")
        for taal, regels in FILTER.items():
            html = self.pagina(taal, reverse("orders:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in FILTER_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


RIJ = {
    "nl": (
        "Klaar melden",
        "Adres aanvullen",
        "Ingepakt melden",
        "Label opnieuw proberen",
        "Bezorgd melden",
        ">Pakbon<",
        "GESPLITST",
        "Deel ",
        "Verzending: ",
    ),
    "en": (
        "Mark as ready",
        "Complete address",
        "Mark as packed",
        "Retry shipping label",
        "Mark as delivered",
        ">Packing slip<",
        "SPLIT",
        "Part ",
        "Shipping: ",
    ),
    "de": (
        "Als fertig melden",
        "Adresse ergänzen",
        "Als verpackt melden",
        "Versandetikett erneut versuchen",
        "Als zugestellt melden",
        ">Lieferschein<",
        "GETEILT",
        "Teil ",
        "Versand: ",
    ),
    "fr": (
        "Marquer comme prête",
        "Compléter l’adresse",
        "Marquer comme emballée",
        "Réessayer l’étiquette d’expédition",
        "Marquer comme livrée",
        ">Bon de livraison<",
        "SCINDÉE",
        "Partie ",
        "Expédition : ",
    ),
}
RIJ_ALLEEN_NL = (
    "Klaar melden",
    "Adres aanvullen",
    "Ingepakt melden",
    "Label opnieuw",
    "Bezorgd melden",
    ">Pakbon<",
    "GESPLITST",
    "Herhaalbestelling",
    "Persoonlijke tekst",
)


@override_settings(ALLOWED_HOSTS=["*"])
class LijstRijTests(BestellingTaalTestCase):
    def test_rij_en_rijmenu_per_taal(self) -> None:
        self.maak_bestelling()
        for taal, regels in RIJ.items():
            html = self.pagina(taal, reverse("orders:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in RIJ_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


BULK = {
    "nl": (
        "Voltooien<template",
        "Print pakbonnen",
        "Acties voor de selectie",
        "Meer laden",
        "geselecteerd",
        "Labels maken",
    ),
    "en": (
        "Complete<template",
        "Print packing slips",
        "Actions for the selection",
        "Load more",
        "selected",
        "Create shipping labels",
    ),
    "de": (
        "Abschließen<template",
        "Lieferscheine drucken",
        "Aktionen für die Auswahl",
        "Mehr laden",
        "ausgewählt",
        "Versandetiketten erstellen",
    ),
    "fr": (
        "Terminer<template",
        "Imprimer les bons de livraison",
        "Actions pour la sélection",
        "Charger plus",
        "sélectionnée(s)",
        "Créer les étiquettes d’expédition",
    ),
}
BULK_ALLEEN_NL = (
    "Voltooien<template",
    "Print pakbonnen",
    "Acties voor de selectie",
    "Meer laden",
    "geselecteerd",
    "Labels maken",
    "Geen bestellingen voor dit filter",
    "Zodra klanten",
    "+ Eerste bestelling",
)
LEEG = {
    "nl": ("+ Eerste bestelling", "Zodra klanten bestellen"),
    "en": ("+ First order", "As soon as customers order"),
    "de": ("+ Erste Bestellung", "Sobald Kunden bestellen"),
    "fr": ("+ Première commande", "Dès que des clients commandent"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class LijstBulkEnLeegTests(BestellingTaalTestCase):
    def test_bulkacties_en_lege_stand_per_taal(self) -> None:
        for taal in BULK:
            html = self.pagina(taal, reverse("orders:list"))
            for regel in (
                BULK[taal]
                + LEEG[taal]
                + ("Geen bestellingen voor dit filter." if taal == "nl" else "",)
            ):
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in BULK_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
