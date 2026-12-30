"""Zijpaneel van de ingredientenlijst in vier talen (BO07T024 en BO07T025).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. De wettelijke allergeenlabels blijven Nederlands (eigen besluit).
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

PANEEL = {
    "nl": (
        "Nieuw ingrediënt",
        ">NIEUW<",
        'placeholder="Bijv. Kamutmeel"',
        "Kostprijs per kg",
        "Suggestie:",
        "+ Voeg toe",
        "Voedingswaarden per 100g",
        "Geen voedingswaarden",
        "Kostprijs/kg",
        "Niet ingesteld",
        "Gewijzigd",
        ">Allergeenvrij<",
        "Geen allergenen ingesteld",
        "Niet gebruikt in recepten",
        "Allergeenvrij – bewust geen allergenen van toepassing",
        ">Aanmaken<",
        "Bloem/Meel",
    ),
    "en": (
        "New ingredient",
        ">NEW<",
        'placeholder="E.g. Kamut flour"',
        "Cost price per kg",
        "Suggestion:",
        "+ Add",
        "Nutrition information per 100 g",
        "No nutrition information",
        "Cost price/kg",
        "Not set",
        "Modified",
        ">Allergen-free<",
        "No allergens set",
        "Not used in recipes",
        "Allergen-free – deliberately no allergens apply",
        ">Create<",
        "Flour",
    ),
    "de": (
        "Neue Zutat",
        ">NEU<",
        'placeholder="Z. B. Kamutmehl"',
        "Selbstkosten pro kg",
        "Vorschlag:",
        "+ Hinzufügen",
        "Nährwerte pro 100 g",
        "Keine Nährwerte",
        "Selbstkosten/kg",
        "Nicht festgelegt",
        "Geändert",
        ">Allergenfrei<",
        "Keine Allergene festgelegt",
        "In keinem Rezept verwendet",
        "Allergenfrei – bewusst keine Allergene zutreffend",
        ">Erstellen<",
        "Mehl",
    ),
    "fr": (
        "Nouvel ingrédient",
        ">NOUVEAU<",
        'placeholder="Par ex. farine de kamut"',
        "Prix de revient par kg",
        "Suggestion :",
        "+ Ajouter",
        "Valeurs nutritionnelles pour 100 g",
        "Pas de valeurs nutritionnelles",
        "Prix de revient/kg",
        "Non défini",
        "Modifié",
        ">Sans allergène<",
        "Aucun allergène défini",
        "Utilisé dans aucune recette",
        "Sans allergène – aucun allergène ne s’applique, volontairement",
        ">Créer<",
        "Farine",
    ),
}
ZINNEN = {
    "nl": ("Gebruikt in %(aantal)s recept", "Gebruikt in %(aantal)s recepten"),
    "en": ("Used in %(aantal)s recipe", "Used in %(aantal)s recipes"),
    "de": ("Verwendet in %(aantal)s Rezept", "Verwendet in %(aantal)s Rezepten"),
    "fr": ("Utilisé dans %(aantal)s recette", "Utilisé dans %(aantal)s recettes"),
}
NEDERLANDS = (
    "Nieuw ingrediënt",
    "Kostprijs per kg",
    "Suggestie:",
    "Voeg toe",
    "Geen voedingswaarden",
    "Niet ingesteld",
    "Gewijzigd",
    "Geen allergenen ingesteld",
    "Niet gebruikt in recepten",
    "bewust geen allergenen",
    "Gebruikt in",
)


@override_settings(ALLOWED_HOSTS=["*"])
class IngredientpaneelTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str) -> str:
        html = self.pagina(taal, reverse("recipes:ingredient_list")).replace("\\u002D", "-")
        # Opmerkingen in het template zijn voor ontwikkelaars en blijven Nederlands.
        return re.sub(r"<!--.*?-->", "", html, flags=re.S)

    def test_paneelteksten_per_taal(self) -> None:
        for taal, teksten in PANEEL.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_gebruikt_in_heeft_plaatshouder_en_enkelvoud_meervoud(self) -> None:
        for taal, zinnen in ZINNEN.items():
            html = self._html(taal)
            for zin in zinnen:
                self.assertIn(zin, html, (taal, zin))
