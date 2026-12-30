"""Instellingen in vier talen: zijbalk (groepen en tabbladen), kop, knop en meldingen (BO08T001 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg.
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from core.test_base import AgendaEnBioAanMixin
from orders.tests_language_hulp import BestellingTaalTestCase

ZIJBALK = {
    "nl": (
        "Bestellen &amp; ophalen",
        "Kassa &amp; printers",
        "Uitstraling",
        "Teksten",
        "Mededelingen",
        "Agenda (website)",
        "Prijscategorieën",
        "Tijdsblokken voor afhaal",
        "Betalingen",
        "Koppelingen",
        "Medewerkers",
        "Beveiliging",
        "Receptcategorieën",
        "Bereidingsdagen",
    ),
    "en": (
        "Ordering &amp; collection",
        "Till &amp; printers",
        "Appearance",
        "Texts",
        "Announcements",
        "Events (website)",
        "Price categories",
        "Collection time slots",
        "Payments",
        "Integrations",
        "Staff",
        "Security",
        "Recipe categories",
        "Preparation days",
    ),
    "de": (
        "Bestellen &amp; Abholen",
        "Kasse &amp; Drucker",
        "Erscheinungsbild",
        "Texte",
        "Mitteilungen",
        "Termine (Website)",
        "Preiskategorien",
        "Zeitfenster für die Abholung",
        "Zahlungen",
        "Integrationen",
        "Mitarbeiter/innen",
        "Sicherheit",
        "Rezeptkategorien",
        "Zubereitungstage",
    ),
    "fr": (
        "Commande et retrait",
        "Caisse et imprimantes",
        "Apparence",
        "Textes",
        "Annonces",
        "Agenda (site web)",
        "Catégories de prix",
        "Créneaux de retrait",
        "Paiements",
        "Intégrations",
        "Personnel",
        "Sécurité",
        "Catégories de recettes",
        "Jours de préparation",
    ),
}


KOP = {
    "nl": ("Instellingen", "Bekijk webshop", "Instellingen navigatie"),
    "en": ("Settings", "View online shop", "Settings navigation"),
    "de": ("Einstellungen", "Onlineshop ansehen", "Navigation der Einstellungen"),
    "fr": ("Paramètres", "Voir la boutique en ligne", "Navigation des paramètres"),
}
BEVESTIGING = {
    "nl": ("Locatie verwijderen", "Medewerker deactiveren", "2FA resetten", "Resetten"),
    "en": ("Delete location", "Deactivate staff member", "Reset 2FA", "Reset"),
    "de": ("Standort löschen", "Mitarbeiter/in deaktivieren", "2FA zurücksetzen", "Zurücksetzen"),
    "fr": (
        "Supprimer le point de vente",
        "Désactiver le membre du personnel",
        "Réinitialiser la 2FA",
        "Réinitialiser",
    ),
}
OPGESLAGEN = {
    "nl": "Instellingen opgeslagen",
    "en": "Settings saved",
    "de": "Einstellungen gespeichert",
    "fr": "Paramètres enregistrés",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenSchilTaalTests(AgendaEnBioAanMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save()

    def _zijbalk(self, taal: str) -> str:
        url = reverse("core:settings_tab", kwargs={"tab": "bedrijf"})
        html = self.pagina(taal, url)
        deel = re.search(r"<nav class=\"settings-sidebar\".*?</nav>", html, flags=re.S)
        assert deel is not None
        return deel.group(0)

    def test_zijbalk_per_taal(self) -> None:
        for taal, teksten in ZIJBALK.items():
            zijbalk = self._zijbalk(taal)
            for tekst in teksten:
                self.assertIn(f">{tekst}<", zijbalk, (taal, tekst))
            if taal != "nl":
                for nl in ZIJBALK["nl"]:
                    self.assertNotIn(f">{nl}<", zijbalk, (taal, nl))

    def test_kop_en_bevestigingen_per_taal(self) -> None:
        self.tenant.domain = "proef.example.com"
        self.tenant.save()
        url = reverse("core:settings_tab", kwargs={"tab": "bedrijf"})
        for taal in KOP:
            html = self.pagina(taal, url)
            for tekst in KOP[taal]:
                self.assertIn(tekst, html, (taal, tekst))
            for tekst in BEVESTIGING[taal]:
                self.assertIn(f"'{tekst}'", html.replace("\\u002D", "-"), (taal, tekst))
            if taal != "nl":
                for nl in (">Bekijk webshop", "Instellingen navigatie", "Weet je zeker dat je"):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_melding_na_opslaan_per_taal(self) -> None:
        url = reverse("core:settings_tab", kwargs={"tab": "recepturen"})
        for taal, tekst in OPGESLAGEN.items():
            antwoord = self.client_voor(taal).post(
                url,
                {
                    "default_production_loss": "2",
                    "default_bake_loss": "10",
                    "default_input_mode": "gram",
                },
                follow=True,
            )
            self.assertIn(f"'{tekst}'", antwoord.content.decode(), taal)
