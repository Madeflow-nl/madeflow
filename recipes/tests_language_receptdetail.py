"""Het receptscherm (bekijken en bewerken) in de backoffice in vier talen (BO07T008 en verder).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Receptnamen, stappen en ingredientnamen zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from recipes.models import Recipe

# Kop, werkbalk en variantvenster. Sinds R16h toont de kop vooraf geen stuksgewicht van het recept.
KOP = {
    "nl": (
        "Alle wijzigingen opslaan (structuur en productie)",
        "Kopie van dit recept maken",
        "Meer ▾",
        "Variant maken",
        "Ontkoppel basisdeeg",
        "Recept printen",
        "Variant van welk deeg?",
        "Zoek een bestaand recept…",
        "Koppel als basisdeeg",
    ),
    "en": (
        "Save all changes (structure and production)",
        "Make a copy of this recipe",
        "More ▾",
        "Create variant",
        "Unlink base dough",
        "Print recipe",
        "Variant of which dough?",
        "Search for an existing recipe…",
        "Link as base dough",
    ),
    "de": (
        "Alle Änderungen speichern (Struktur und Produktion)",
        "Kopie dieses Rezepts erstellen",
        "Mehr ▾",
        "Variante erstellen",
        "Grundteig entkoppeln",
        "Rezept drucken",
        "Variante von welchem Teig?",
        "Bestehendes Rezept suchen…",
        "Als Grundteig verknüpfen",
    ),
    "fr": (
        "Enregistrer toutes les modifications (structure et production)",
        "Créer une copie de cette recette",
        "Plus ▾",
        "Créer une variante",
        "Dissocier la pâte de base",
        "Imprimer la recette",
        "Variante de quelle pâte ?",
        "Rechercher une recette existante…",
        "Associer comme pâte de base",
    ),
}
KOP_NEDERLANDS = (
    "g per stuk",
    "Kopie van dit recept maken",
    "Variant maken",
    "Ontkoppel basisdeeg",
    "Recept printen",
    "Variant van welk deeg?",
    "Koppel als basisdeeg",
)
# Structuur en bereiding (Alpine-zinnen met plaatshouder staan zoals ze in de pagina staan).
STRUCTUUR = {
    "nl": (
        "Structuur",
        "Ingrediënt",
        "Gram",
        "via %(naam)s",
        "%(aantal)s ing.",
        "wijzigingen gelden overal",
        "gebruikt in %(aantal)s recepten",
        "Open recept",
        "Je verlaat dit recept en gaat naar het subrecept zelf",
        "Gewicht van subrecept %(naam)s",
        "Sleep om te herschikken",
    ),
    "en": (
        "Structure",
        "Ingredient",
        "Grams",
        "via %(naam)s",
        "%(aantal)s ingr.",
        "changes apply everywhere",
        "used in %(aantal)s recipes",
        "Open recipe",
        "You leave this recipe and go to the sub-recipe itself",
        "Weight of sub-recipe %(naam)s",
        "Drag to reorder",
    ),
    "de": (
        "Struktur",
        "Zutat",
        "Gramm",
        "über %(naam)s",
        "%(aantal)s Zut.",
        "Änderungen gelten überall",
        "verwendet in %(aantal)s Rezepten",
        "Rezept öffnen",
        "Du verlässt dieses Rezept und gehst zum Unterrezept selbst",
        "Gewicht des Unterrezepts %(naam)s",
        "Zum Neuordnen ziehen",
    ),
    "fr": (
        "Structure",
        "Ingrédient",
        "Grammes",
        "via %(naam)s",
        "%(aantal)s ingr.",
        "les modifications s’appliquent partout",
        "utilisée dans %(aantal)s recettes",
        "Ouvrir la recette",
        "Vous quittez cette recette pour aller à la sous-recette elle-même",
        "Poids de la sous-recette %(naam)s",
        "Glisser pour réorganiser",
    ),
}
STRUCTUUR_NEDERLANDS = ("Sleep om te herschikken", "Open dit subrecept", "gebruikt in %(aantal)s")
BEREIDING = {
    "nl": (
        "Bereiding",
        "stappen direct bewerkbaar · sleep om te herschikken",
        "Instructies",
        'placeholder="Beschrijf deze stap..."',
        "Stap %(nummer)s",
        "Duur in minuten voor stap %(nummer)s",
        "Temperatuur voor stap %(nummer)s",
        'aria-label="Stap verwijderen"',
        "+ Stap</button>",
    ),
    "en": (
        "Preparation",
        "steps are directly editable · drag to reorder",
        "Instructions",
        'placeholder="Describe this step..."',
        "Step %(nummer)s",
        "Duration in minutes for step %(nummer)s",
        "Temperature for step %(nummer)s",
        'aria-label="Remove step"',
        "+ Step</button>",
    ),
    "de": (
        "Zubereitung",
        "Schritte direkt bearbeitbar · zum Neuordnen ziehen",
        "Anleitung",
        'placeholder="Beschreibe diesen Schritt..."',
        "Schritt %(nummer)s",
        "Dauer in Minuten für Schritt %(nummer)s",
        "Temperatur für Schritt %(nummer)s",
        'aria-label="Schritt entfernen"',
        "+ Schritt</button>",
    ),
    "fr": (
        "Préparation",
        "étapes modifiables directement · glisser pour réorganiser",
        "Instructions",
        'placeholder="Décrivez cette étape..."',
        "Étape %(nummer)s",
        "Durée en minutes pour l’étape %(nummer)s",
        "Température pour l’étape %(nummer)s",
        'aria-label="Supprimer l’étape"',
        "+ Étape</button>",
    ),
}
BEREIDING_NEDERLANDS = ("Beschrijf deze stap", "Stap verwijderen", "+ Stap</button>", "Instructies")
# Ingredientrijen, meel-controle en subrecept-kiezer.
RIJEN = {
    "nl": (
        "Gram voor %(naam)s",
        "Percentage voor %(naam)s",
        "Meel is het anker (samen 100%)",
        "Geen meel-anker: percentage niet beschikbaar",
        "Meel telt op tot 100% - klopt",
        "Meel telt op tot %(som)s% - check je meel-anker",
        "Markeer als weekwater (telt dan niet mee voor de hydratatie)",
        "+ Ingrediënt",
        "+ Subrecept",
        "Zoek een recept...",
        "Of nieuw subrecept: naam...",
        "Maak aan",
        "Subtotaal %(naam)s",
        ">grondstof</span>",
        ">meel</span>",
    ),
    "en": (
        "Grams for %(naam)s",
        "Percentage for %(naam)s",
        "Flour is the anchor (together 100%)",
        "No flour anchor: percentage not available",
        "Flour adds up to 100% - correct",
        "Flour adds up to %(som)s% - check your flour anchor",
        "Mark as soak water (then not counted in hydration)",
        "+ Ingredient",
        "+ Sub-recipe",
        "Search for a recipe...",
        "Or new sub-recipe: name...",
        "Create",
        "Subtotal %(naam)s",
        ">raw material</span>",
        ">flour</span>",
    ),
    "de": (
        "Gramm für %(naam)s",
        "Prozentsatz für %(naam)s",
        "Mehl ist der Anker (zusammen 100 %)",
        "Kein Mehl-Anker: Prozentsatz nicht verfügbar",
        "Mehl ergibt 100 % - stimmt",
        "Mehl ergibt %(som)s % - prüfe deinen Mehl-Anker",
        "Als Quellwasser markieren (zählt dann nicht zur Hydration)",
        "+ Zutat",
        "+ Unterrezept",
        "Rezept suchen...",
        "Oder neues Unterrezept: Name...",
        "Anlegen",
        "Zwischensumme %(naam)s",
        ">Rohstoff</span>",
        ">Mehl</span>",
    ),
    "fr": (
        "Grammes pour %(naam)s",
        "Pourcentage pour %(naam)s",
        "La farine est l’ancre (ensemble 100 %)",
        "Pas d’ancre farine : pourcentage indisponible",
        "La farine totalise 100 % - correct",
        "La farine totalise %(som)s % - vérifiez votre ancre farine",
        "Marquer comme eau de trempage (ne compte alors pas dans l’hydratation)",
        "+ Ingrédient",
        "+ Sous-recette",
        "Rechercher une recette...",
        "Ou nouvelle sous-recette : nom...",
        "Créer",
        "Sous-total %(naam)s",
        ">matière première</span>",
        ">farine</span>",
    ),
}
RIJEN_NEDERLANDS = (
    "Gram voor",
    "Meel is het anker",
    "Subtotaal",
    "Maak aan",
    "grondstof",
    "+ Subrecept",
)
# Zijkolom Productie.
PRODUCTIE = {
    "nl": (
        "Maak je altijd dezelfde hoeveelheid deeg?",
        "Nee, zoveel als er besteld is",
        "Ja, altijd hetzelfde",
        "Batchgrootte in stuks",
        ">st</span>",
        "Stuksgewicht (na bakken)",
        "Batchgewicht in gram",
        "Productieverlies",
        "Bakverlies in procenten",
        "Bakkerij-standaard %(pct)s% - leeg veld volgt de standaard",
        "Hydratatie (excl. weekwater)",
        "%(gram)s g weekwater niet meegeteld",
        "de grammen in de structuur zijn 1 batch",
    ),
    "en": (
        "Do you always make the same amount of dough?",
        "No, as much as has been ordered",
        "Yes, always the same",
        "Batch size in pieces",
        ">pcs</span>",
        "Piece weight (after baking)",
        "Batch weight in grams",
        "Production loss",
        "Bake loss in percent",
        "Bakery default %(pct)s% - an empty field follows the default",
        "Hydration (excl. soak water)",
        "%(gram)s g soak water not counted",
        "the grams in the structure are 1 batch",
    ),
    "de": (
        "Machst du immer die gleiche Menge Teig?",
        "Nein, so viel wie bestellt ist",
        "Ja, immer gleich viel",
        "Batchgröße in Stück",
        ">Stk.</span>",
        "Stückgewicht (nach dem Backen)",
        "Batchgewicht in Gramm",
        "Produktionsverlust",
        "Backverlust in Prozent",
        "Bäckerei-Standard %(pct)s % - ein leeres Feld folgt dem Standard",
        "Hydration (ohne Quellwasser)",
        "%(gram)s g Quellwasser nicht mitgezählt",
        "Die Gramm in der Struktur entsprechen 1 Batch",
    ),
    "fr": (
        "Faites-vous toujours la même quantité de pâte ?",
        "Non, autant que ce qui est commandé",
        "Oui, toujours la même",
        "Taille du lot en pièces",
        ">pce</span>",
        "Poids par pièce (après cuisson)",
        "Poids du lot en grammes",
        "Perte de production",
        "Perte à la cuisson en pourcentage",
        "Standard de la boulangerie %(pct)s % - un champ vide suit le standard",
        "Hydratation (hors eau de trempage)",
        "%(gram)s g d’eau de trempage non comptés",
        "les grammes dans la structure correspondent à 1 lot",
    ),
}
PRODUCTIE_NEDERLANDS = (
    "Maak je altijd dezelfde hoeveelheid deeg?",
    "Batchgrootte",
    "Eindgewicht",
    "Bakverlies",
    "weekwater niet meegeteld",
)
# Zijkolom Voorraad, Kostprijs, Allergenen en Gebruikt in.
ZIJKOLOM = {
    "nl": (
        "Voorraad bijhouden",
        "Voorraad-uitgang",
        "Verkoop (per stuk)",
        "Verbruik (per gram)",
        "Uitgang = hoe je dit artikel gebruikt.",
        "Aan = de geschatte voorraad verschijnt als chip",
        "zonder prijs: %(lijst)s",
        "op basis van ingrediëntprijzen",
        "nog geen kostprijs: vul ingrediëntprijzen in",
        "Uit: %(lijst)s",
        "geen allergenen afgeleid uit de ingrediënten",
        "nog niet gecontroleerd: %(lijst)s",
        "automatisch afgeleid uit de ingrediënten",
        "Gebruikt in",
        "geen product gekoppeld aan dit recept",
        "geen ander recept gebruikt dit recept",
        "%(aantal)s producten",
        "%(aantal)s recepten",
    ),
    "en": (
        "Track stock",
        "Stock outflow",
        "Sale (per piece)",
        "Consumption (per gram)",
        "Outflow = how you use this item.",
        "On = the estimated stock appears as a chip",
        "without price: %(lijst)s",
        "based on ingredient prices",
        "no cost price yet: enter ingredient prices",
        "From: %(lijst)s",
        "no allergens derived from the ingredients",
        "not yet checked: %(lijst)s",
        "derived automatically from the ingredients",
        "Used in",
        "no product linked to this recipe",
        "no other recipe uses this recipe",
        "%(aantal)s products",
        "%(aantal)s recipes",
    ),
    "de": (
        "Bestand verwalten",
        "Bestandsabgang",
        "Verkauf (pro Stück)",
        "Verbrauch (pro Gramm)",
        "Abgang = wie du diesen Artikel verwendest.",
        "An = der geschätzte Bestand erscheint als Chip",
        "ohne Preis: %(lijst)s",
        "auf Basis der Zutatenpreise",
        "noch keine Selbstkosten: Zutatenpreise eintragen",
        "Aus: %(lijst)s",
        "keine Allergene aus den Zutaten abgeleitet",
        "noch nicht geprüft: %(lijst)s",
        "automatisch aus den Zutaten abgeleitet",
        "Verwendet in",
        "kein Produkt mit diesem Rezept verknüpft",
        "kein anderes Rezept verwendet dieses Rezept",
        "%(aantal)s Produkte",
        "%(aantal)s Rezepte",
    ),
    "fr": (
        "Suivre le stock",
        "Sortie de stock",
        "Vente (par pièce)",
        "Consommation (par gramme)",
        "Sortie = la façon dont vous utilisez cet article.",
        "Activé = le stock estimé apparaît sous forme de pastille",
        "sans prix : %(lijst)s",
        "sur la base des prix des ingrédients",
        "pas encore de prix de revient : renseignez les prix des ingrédients",
        "De : %(lijst)s",
        "aucun allergène déduit des ingrédients",
        "pas encore vérifié : %(lijst)s",
        "déduit automatiquement des ingrédients",
        "Utilisé dans",
        "aucun produit lié à cette recette",
        "aucune autre recette n’utilise cette recette",
        "%(aantal)s produits",
        "%(aantal)s recettes",
    ),
}
ZIJKOLOM_NEDERLANDS = (
    "Voorraad bijhouden",
    "op basis van ingrediëntprijzen",
    "geen product gekoppeld",
    "Uitgang = hoe je",
    "Gebruikt in",
)
NIEUW = {"nl": "Nieuw recept", "en": "New recipe", "de": "Neues Rezept", "fr": "Nouvelle recette"}
NAAM = {
    "nl": "Naam van het nieuwe recept",
    "en": "Name of the new recipe",
    "de": "Name des neuen Rezepts",
    "fr": "Nom de la nouvelle recette",
}


@override_settings(ALLOWED_HOSTS=["*"])
class ReceptdetailTaalTests(BestellingTaalTestCase):
    def _recept(self) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant, name="Desembrood Proef", final_weight=Decimal("450")
        )

    def _html(self, taal: str, recept: Recipe | None) -> str:
        if recept is None:
            url = reverse("recipes:recipe_detail_new")
        else:
            url = reverse("recipes:recipe_detail", args=[recept.pk])
        # escapejs schrijft een streepje in Alpine-zinnen als -; terug naar het teken.
        return self.pagina(taal, url).replace("\\u002D", "-").replace("\\u003B", ";")

    def test_kop_werkbalk_en_variantvenster_per_taal(self) -> None:
        recept = self._recept()
        for taal, teksten in KOP.items():
            html = self._html(taal, recept)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Desembrood Proef", html)
            self.assertNotIn("450 g", html, taal)  # R16h: geen stuksgewicht van het recept
            if taal != "nl":
                for nl in KOP_NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_nieuw_recept_per_taal(self) -> None:
        for taal in KOP:
            html = self._html(taal, None)
            self.assertIn(NIEUW[taal], html, taal)
            self.assertIn(f'placeholder="{NAAM[taal]}"', html, taal)
            if taal != "nl":
                self.assertNotIn("Nieuw recept", html, taal)
                self.assertNotIn("Naam van het nieuwe recept", html, taal)

    def test_structuur_per_taal(self) -> None:
        recept = self._recept()
        for taal, teksten in STRUCTUUR.items():
            html = self._html(taal, recept)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in STRUCTUUR_NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_bereiding_per_taal(self) -> None:
        recept = self._recept()
        for taal, teksten in BEREIDING.items():
            html = self._html(taal, recept)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in BEREIDING_NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_ingredientrijen_en_subrecept_per_taal(self) -> None:
        recept = self._recept()
        for taal, teksten in RIJEN.items():
            html = self._html(taal, recept)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in RIJEN_NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_zijkolom_productie_per_taal(self) -> None:
        recept = self._recept()
        for taal, teksten in PRODUCTIE.items():
            html = self._html(taal, recept)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in PRODUCTIE_NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_zijkolom_voorraad_kostprijs_allergenen_gebruikt_in_per_taal(self) -> None:
        recept = self._recept()
        for taal, teksten in ZIJKOLOM.items():
            html = self._html(taal, recept)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in ZIJKOLOM_NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))
