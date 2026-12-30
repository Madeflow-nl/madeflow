"""De lege staat van lijsten (`_empty_state_weetje.html`) in vier talen (BO04T135 en verder).

De weetjes zelf (`static/data/weetjes.json`) blijven Nederlands; de vaste teksten eromheen
en de hele zinnen van de aanroepende lijsten volgen de paginataal.
"""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

VASTE_TEKSTEN = {
    "nl": ("Wist je dat...", "Lees meer", "Ben je wakker, Bakker?"),
    "en": ("Did you know...", "Read more", "Are you awake, Baker?"),
    "de": ("Wusstest du schon...", "Weiterlesen", "Bist du wach, Bäcker?"),
    "fr": ("Le saviez-vous...", "En savoir plus", "Êtes-vous réveillé, Boulanger ?"),
}
LIJSTEN = {
    "orders:list": {
        "nl": ("Geen bestellingen gevonden", "Geen bestellingen gevonden voor ‘%(zoekterm)s’"),
        "en": ("No orders found", "No orders found for ‘%(zoekterm)s’"),
        "de": ("Keine Bestellungen gefunden", "Keine Bestellungen gefunden für ‚%(zoekterm)s‘"),
        "fr": ("Aucune commande trouvée", "Aucune commande trouvée pour « %(zoekterm)s »"),
    },
    "customers:list": {
        "nl": ("Geen klanten gevonden", "Klanten worden automatisch aangemaakt bij bestellingen."),
        "en": ("No customers found", "Customers are created automatically when orders come in."),
        "de": ("Keine Kunden gefunden", "Kunden werden bei Bestellungen automatisch angelegt."),
        "fr": ("Aucun client trouvé", "Les clients sont créés automatiquement lors des commandes."),
    },
    "products:list": {
        "nl": ("Geen producten gevonden", "Er zijn momenteel geen producten in dit overzicht."),
        "en": ("No products found", "There are currently no products in this overview."),
        "de": ("Keine Produkte gefunden", "Derzeit gibt es keine Produkte in dieser Übersicht."),
        "fr": ("Aucun produit trouvé", "Il n’y a actuellement aucun produit dans cet aperçu."),
    },
    "recipes:ingredient_list": {
        "nl": ("Geen ingrediënten gevonden voor ‘%(zoekterm)s’", "geen ingrediënten in dit"),
        "en": ("No ingredients found for ‘%(zoekterm)s’", "currently no ingredients in this"),
        "de": ("Keine Zutaten gefunden für ‚%(zoekterm)s‘", "Derzeit gibt es keine Zutaten"),
        "fr": ("Aucun ingrédient trouvé pour « %(zoekterm)s »", "aucun ingrédient dans cet"),
    },
    "recipes:recipe_list": {
        "nl": ("Geen recepten gevonden", "Voeg je eerste recept toe om te beginnen."),
        "en": ("No recipes found", "Add your first recipe to get started."),
        "de": ("Keine Rezepte gefunden", "Füge dein erstes Rezept hinzu, um loszulegen."),
        "fr": ("Aucune recette trouvée", "Ajoutez votre première recette pour commencer."),
    },
    "core:settings:receptcategorieen": {
        "nl": ("Geen categorieën gevonden", "Er zijn nog geen categorieën aangemaakt."),
        "en": ("No categories found", "No categories have been created yet."),
        "de": ("Keine Kategorien gefunden", "Es wurden noch keine Kategorien angelegt."),
        "fr": ("Aucune catégorie trouvée", "Aucune catégorie n’a encore été créée."),
    },
}


@override_settings(ALLOWED_HOSTS=["*"])
class LegeStaatTaalTests(BestellingTaalTestCase):
    def _lijst(self, taal: str, naam: str) -> str:
        url = (
            reverse("core:settings_tab", kwargs={"tab": "receptcategorieen"})
            if naam.endswith(":receptcategorieen")
            else reverse(naam)
        )
        response = self.client_voor(taal).get(url, follow=True)
        self.assertEqual(response.status_code, 200, naam)
        return " ".join(response.content.decode().split())

    def test_lijsten_geven_hele_zinnen_en_vaste_teksten_per_taal(self) -> None:
        for naam, per_taal in LIJSTEN.items():
            for taal, zinnen in per_taal.items():
                html = self._lijst(taal, naam)
                for tekst in zinnen + VASTE_TEKSTEN[taal]:
                    self.assertIn(tekst.replace("'", "&#x27;"), html, (naam, taal, tekst))
                if taal != "nl":
                    self.assertNotIn("Wist je dat", html, (naam, taal))
