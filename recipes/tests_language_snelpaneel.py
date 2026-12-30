"""Snelpaneel van de receptenlijst in vier talen (BO07T022 en BO07T023).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Receptnamen en ingrediëntnamen zijn eigen inhoud.
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

H = "-"

# Per taal: teksten die het snelpaneel zelf toont, in dezelfde volgorde.
PANEEL = {
    "nl": (
        "Componenten",
        "Productieverlies",
        "Bakverlies",
        "Geen eindgewicht ingesteld — alleen percentages beschikbaar.",
        "Voorbereiding",
        "zie Voorbereiding",
        "Subtotaal hoofddeeg",
        "Afwerking",
        "Totaaloverzicht",
        "Alle ingredienten",
        "Samenvatting",
        "Doelgewicht per stuk",
        "Totaal deeggewicht",
        "Verwachte opbrengst",
        "Niet alle ingrediënten hebben voedingswaarden.",
        "waarvan verzadigd vet",
        "Gekoppelde producten",
        "Bekijk volledig",
    ),
    "en": (
        "Components",
        "Production loss",
        "Bake loss",
        "No final weight set — only percentages available.",
        "Prep",
        "see Prep",
        "Main dough subtotal",
        "Finishing",
        "Total overview",
        "All ingredients",
        "Summary",
        "Target weight per piece",
        "Total dough weight",
        "Expected yield",
        "Not all ingredients have nutrition information.",
        "of which saturates",
        "Linked products",
        "View in full",
    ),
    "de": (
        "Komponenten",
        "Produktionsverlust",
        "Backverlust",
        "Kein Endgewicht festgelegt — nur Prozentwerte verfügbar.",
        "Vorbereitung",
        "siehe Vorbereitung",
        "Zwischensumme Hauptteig",
        "Fertigstellung",
        "Gesamtübersicht",
        "Alle Zutaten",
        "Zusammenfassung",
        "Zielgewicht pro Stück",
        "Gesamtteiggewicht",
        "Erwarteter Ertrag",
        "Nicht alle Zutaten haben Nährwerte.",
        "davon gesättigte Fettsäuren",
        "Verknüpfte Produkte",
        "Vollständig ansehen",
    ),
    "fr": (
        "Composants",
        "Perte de production",
        "Perte à la cuisson",
        "Aucun poids final défini — seuls les pourcentages sont disponibles.",
        "Préparation préalable",
        "voir Préparation préalable",
        "Sous-total pâte principale",
        "Finition",
        "Vue d’ensemble des totaux",
        "Tous les ingrédients",
        "Récapitulatif",
        "Poids cible par pièce",
        "Poids total de la pâte",
        "Rendement attendu",
        "Tous les ingrédients n’ont pas de valeurs nutritionnelles.",
        "dont acides gras saturés",
        "Produits liés",
        "Voir en entier",
    ),
}
# Alpine-zinnen met plaatshouder, zoals ze in de pagina staan.
ZINNEN = {
    "nl": (
        "%(uren)su van tevoren",
        "%(aantal)s ing.",
        "Bereidingswijze " + H + " %(aantal)s stappen",
        "Verlies (prod. %(productie)s% + bak %(bak)s%)",
        "Ontbrekend: %(lijst)s.",
    ),
    "en": (
        "%(uren)sh in advance",
        "%(aantal)s ingr.",
        "Method " + H + " %(aantal)s steps",
        "Loss (prod. %(productie)s% + bake %(bak)s%)",
        "Missing: %(lijst)s.",
    ),
    "de": (
        "%(uren)s Std. vorher",
        "%(aantal)s Zut.",
        "Zubereitung " + H + " %(aantal)s Schritte",
        "Verlust (Prod. %(productie)s % + Backen %(bak)s %)",
        "Fehlend: %(lijst)s.",
    ),
    "fr": (
        "%(uren)s h à l’avance",
        "%(aantal)s ingr.",
        "Préparation " + H + " %(aantal)s étapes",
        "Perte (prod. %(productie)s % + cuisson %(bak)s %)",
        "Manquant : %(lijst)s.",
    ),
}
NEDERLANDS = (
    "Componenten",
    "Totaaloverzicht",
    "Samenvatting",
    "Gekoppelde producten",
    "Bekijk volledig",
    "Doelgewicht per stuk",
    "Verwachte opbrengst",
    "Subtotaal hoofddeeg",
    "van tevoren",
    "Ontbrekend:",
)


@override_settings(ALLOWED_HOSTS=["*"])
class SnelpaneelReceptenlijstTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str) -> str:
        # escapejs schrijft een streepje in Alpine-zinnen als -; terug naar het teken.
        html = self.pagina(taal, reverse("recipes:recipe_list")).replace("\\u002D", "-")
        # Opmerkingen in het template zijn voor ontwikkelaars en blijven Nederlands.
        return re.sub(r"<!--.*?-->", "", html, flags=re.S)

    def test_panelteksten_per_taal(self) -> None:
        for taal, teksten in PANEEL.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_alpinezinnen_hebben_hun_plaatshouder(self) -> None:
        for taal, zinnen in ZINNEN.items():
            html = self._html(taal)
            for zin in zinnen:
                self.assertIn(zin, html, (taal, zin))
            if taal != "nl":
                for nl in ("u van tevoren", "Bereidingswijze", "Verlies (prod."):
                    self.assertNotIn(nl, html, (taal, nl))
