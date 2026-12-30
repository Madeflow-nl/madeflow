"""De ingredientenlijst in de backoffice in vier talen (BO07T005 en verder).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Ingredientnamen zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

import json

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from recipes.models import Recipe

LIJST = {
    "nl": (
        "Ingrediënten",
        "Kostprijs",
        "Voedingswaarden",
        "Alle <span",
        "Aandacht nodig",
        "Gearchiveerd",
        "Alle categorieën",
        "Zoeken...",
        "+ Nieuw</button>",
        ">Vrij</span>",
        "+ Nieuw ingrediënt",
        "%(aantal)s/%(totaal)s ingrediënten",
    ),
    "en": (
        "Ingredients",
        "Cost price",
        "Nutrition information",
        "All <span",
        "Needs attention",
        "Archived",
        "All categories",
        "Search...",
        "+ New</button>",
        ">Free</span>",
        "+ New ingredient",
        "%(aantal)s/%(totaal)s ingredients",
    ),
    "de": (
        "Zutaten",
        "Selbstkosten",
        "Nährwerte",
        "Alle <span",
        "Handlungsbedarf",
        "Archiviert",
        "Alle Kategorien",
        "Suchen...",
        "+ Neu</button>",
        ">Frei</span>",
        "+ Neue Zutat",
        "%(aantal)s/%(totaal)s Zutaten",
    ),
    "fr": (
        "Ingrédients",
        "Prix de revient",
        "Valeurs nutritionnelles",
        "Tous <span",
        "Attention requise",
        "Archivé",
        "Toutes les catégories",
        "Rechercher...",
        "+ Nouveau</button>",
        ">Sans</span>",
        "+ Nouvel ingrédient",
        "%(aantal)s/%(totaal)s ingrédients",
    ),
}
NEDERLANDS = (
    ">Kostprijs</div>",
    'aria-label="Aandacht nodig"',
    "Alle categorieën",
    "+ Nieuw</button>",
    ">Vrij</span>",
    "+ Nieuw ingrediënt",
    "Ingrediënten</h1>",
)

# Categoriekeuzes van de ingredientenlijst (alleen de weergave; de modelkeuzes blijven staan).
CATEGORIEEN = {
    "nl": ("Bloem/Meel", "Vloeistof", "Vet", "Zout", "Gist/Desem", "Overig"),
    "en": ("Flour", "Liquid", "Fat", "Salt", "Yeast/Sourdough", "Other"),
    "de": ("Mehl", "Flüssigkeit", "Fett", "Salz", "Hefe/Sauerteig", "Sonstiges"),
    "fr": ("Farine", "Liquide", "Matière grasse", "Sel", "Levure/Levain", "Autre"),
}
# Meldingen bij archiveren en terugzetten van een recept.
MELDINGEN = {
    "nl": ('Recept "Proefbrood" is gearchiveerd.', 'Recept "Proefbrood" is teruggezet.'),
    "en": ('Recipe "Proefbrood" has been archived.', 'Recipe "Proefbrood" has been restored.'),
    "de": (
        "Das Rezept „Proefbrood“ wurde archiviert.",
        "Das Rezept „Proefbrood“ wurde wiederhergestellt.",
    ),
    "fr": (
        "La recette « Proefbrood » a été archivée.",
        "La recette « Proefbrood » a été restaurée.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class IngredientenlijstTaalTests(BestellingTaalTestCase):
    def test_kop_tabs_en_kolommen_per_taal(self) -> None:
        for taal, teksten in LIJST.items():
            html = self.pagina(taal, reverse("recipes:ingredient_list"))
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_categoriekeuzes_per_taal(self) -> None:
        for taal, labels in CATEGORIEEN.items():
            html = self.pagina(taal, reverse("recipes:ingredient_list"))
            for label in labels:
                self.assertIn(f'"label": {json.dumps(label)}', html, (taal, label))
            if taal != "nl":
                self.assertNotIn('"label": "Bloem/Meel"', html, taal)

    def test_meldingen_bij_archiveren_en_terugzetten_per_taal(self) -> None:
        for taal, (gearchiveerd, teruggezet) in MELDINGEN.items():
            recept = Recipe.objects.create(tenant=self.tenant, name="Proefbrood")
            client = self.client_voor(taal)
            tekst = client.post(
                reverse("recipes:recipe_delete", args=[recept.pk]), follow=True
            ).content.decode()
            self.assertIn(gearchiveerd, tekst.replace("\\u0022", '"'), taal)
            tekst = client.post(
                reverse("recipes:recipe_restore", args=[recept.pk]), follow=True
            ).content.decode()
            self.assertIn(teruggezet, tekst.replace("\\u0022", '"'), taal)
            recept.delete()
