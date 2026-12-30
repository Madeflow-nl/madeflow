"""De productlijst in de backoffice in vier talen (BO05T001 en verder).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Productnamen en categorienamen zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

# Per taal: teksten die het template zelf toont (platformtekst).
KOP = {
    "nl": ("Nieuw product", "Inactief", "Archief", "Varianten", "Deactiveren", "Webshop aan"),
    "en": ("New product", "Inactive", "Archive", "Variants", "Deactivate", "Online shop on"),
    "de": ("Neues Produkt", "Inaktiv", "Archiv", "Varianten", "Deaktivieren", "Onlineshop an"),
    "fr": (
        "Nouveau produit",
        "Inactifs",
        "Archivés",
        "Variantes",
        "Désactiver",
        "Boutique en ligne activée",
    ),
}
# Alpine-zinnen met plaatshouder, zoals ze in de pagina staan.
ZINNEN = {
    "nl": (
        "%(aantal)s categorieën",
        "%(aantal)s totaal",
        "%(aantal)s geselecteerd",
    ),
    "en": (
        "%(aantal)s categories",
        "%(aantal)s in total",
        "%(aantal)s selected",
    ),
    "de": (
        "%(aantal)s Kategorien",
        "%(aantal)s insgesamt",
        "%(aantal)s ausgewählt",
    ),
    "fr": (
        "%(aantal)s catégories",
        "%(aantal)s au total",
        "%(aantal)s sélectionné(s)",
    ),
}
NEDERLANDS = ("Nieuw product", "Archief", "Webshop aan", "geselecteerd")


# Categorietabel en tooltips: de tabel staat altijd in de pagina, ook als het tabblad dicht is.
CATEGORIEEN = {
    "nl": (
        "Grootboek",
        "Sleep om te herordenen",
        "De Alles-pagina in de webshop",
        "Zin voor Google toevoegen",
    ),
    "en": (
        "Ledger account",
        "Drag to reorder",
        "The All page in the online shop",
        "Add sentence for Google",
    ),
    "de": (
        "Sachkonto",
        "Zum Neuordnen ziehen",
        "Die Seite Alle im Onlineshop",
        "Satz für Google hinzufügen",
    ),
    "fr": (
        "Compte comptable",
        "Glisser pour réorganiser",
        "La page Tout dans la boutique en ligne",
        "Ajouter une phrase pour Google",
    ),
}
MENU = {
    "nl": ("Dupliceren", "Terugzetten", "Verkooplimieten: %(limieten)s", "Getoond op homepage"),
    "en": ("Duplicate", "Restore", "Sales limits: %(limieten)s", "Shown on the homepage"),
    "de": (
        "Duplizieren",
        "Wiederherstellen",
        "Verkaufslimits: %(limieten)s",
        "Auf der Startseite angezeigt",
    ),
    "fr": (
        "Dupliquer",
        "Restaurer",
        "Limites de vente : %(limieten)s",
        "Affiché sur la page d’accueil",
    ),
}


# Sorteerpaneel en lege staat van de categorieën.
PANEEL = {
    "nl": (
        "Volgorde opgeslagen",
        "Nog geen producten in deze categorie.",
        "Alleen voor de pagina %(naam)s in de webshop.",
        "Categorie naam...",
        "Nog geen categorieën aangemaakt.",
    ),
    "en": (
        "Order saved",
        "No products in this category yet.",
        "Only for the %(naam)s page in the online shop.",
        "Category name...",
        "No categories created yet.",
    ),
    "de": (
        "Reihenfolge gespeichert",
        "Noch keine Produkte in dieser Kategorie.",
        "Nur für die Seite %(naam)s im Onlineshop.",
        "Kategoriename...",
        "Noch keine Kategorien angelegt.",
    ),
    "fr": (
        "Ordre enregistré",
        "Aucun produit dans cette catégorie pour le moment.",
        "Uniquement pour la page %(naam)s dans la boutique en ligne.",
        "Nom de la catégorie...",
        "Aucune catégorie créée pour le moment.",
    ),
}


# Snelpaneel (quick view) naast de lijst: schakelaars, beschikbaarheid en limieten.
SNELPANEEL = {
    "nl": (
        "Product actief",
        "Houd voorraad bij",
        "Seizoensartikel",
        "Bekijk per dag",
        "Daglimiet %(aantal)s",
        "Bijna op drempel: %(aantal)s",
    ),
    "en": (
        "Product active",
        "Track stock",
        "Seasonal item",
        "View per day",
        "Daily limit %(aantal)s",
        "Low-stock threshold: %(aantal)s",
    ),
    "de": (
        "Produkt aktiv",
        "Bestand verwalten",
        "Saisonartikel",
        "Pro Tag ansehen",
        "Tageslimit %(aantal)s",
        "Schwelle für „fast ausverkauft“: %(aantal)s",
    ),
    "fr": (
        "Produit actif",
        "Suivre le stock",
        "Article de saison",
        "Voir par jour",
        "Limite journalière %(aantal)s",
        "Seuil « bientôt épuisé » : %(aantal)s",
    ),
}


# Snelpaneel, onderste helft: prijzen, recept en geschiedenis.
SNELPANEEL_ONDER = {
    "nl": (
        "Periode %(van)s t/m %(tot)s: %(aantal)s",
        "incl. %(procent)s BTW",
        "Geen recept gekoppeld",
        "Geen wijzigingen",
        "Activeer product om prijzen te beheren",
    ),
    "en": (
        "Period %(van)s to %(tot)s: %(aantal)s",
        "incl. %(procent)s VAT",
        "No recipe linked",
        "No changes",
        "Activate the product to manage prices",
    ),
    "de": (
        "Zeitraum %(van)s bis %(tot)s: %(aantal)s",
        "inkl. %(procent)s MwSt.",
        "Kein Rezept verknüpft",
        "Keine Änderungen",
        "Aktiviere das Produkt, um Preise zu verwalten",
    ),
    "fr": (
        "Période du %(van)s au %(tot)s : %(aantal)s",
        "TVA %(procent)s comprise",
        "Aucune recette liée",
        "Aucune modification",
        "Activez le produit pour gérer les prix",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductlijstTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str) -> str:
        # escapejs schrijft een streepje in Alpine-zinnen als \u002D; terug naar het teken.
        return self.pagina(taal, reverse("products:list")).replace("\\u002D", "-")

    def test_kop_tabs_en_acties_per_taal(self) -> None:
        for taal, teksten in KOP.items():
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

    def test_categorietabel_en_kebabmenu_per_taal(self) -> None:
        for taal in KOP:
            html = self._html(taal)
            for tekst in CATEGORIEEN[taal] + MENU[taal]:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in ("Grootboek", "Sleep om te herordenen", "Getoond op homepage"):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_sorteerpaneel_per_taal(self) -> None:
        for taal in KOP:
            html = self._html(taal)
            for tekst in PANEEL[taal]:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in (
                    "Volgorde opgeslagen",
                    "Nog geen producten in deze categorie",
                    "Categorie naam",
                ):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_snelpaneel_per_taal(self) -> None:
        for taal in KOP:
            html = self._html(taal)
            for tekst in SNELPANEEL[taal]:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in (
                    "Product actief",
                    "Houd voorraad bij",
                    "Seizoensartikel",
                    "Bepaalde dagen",
                ):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_snelpaneel_onderste_helft_per_taal(self) -> None:
        for taal in KOP:
            html = self._html(taal)
            for tekst in SNELPANEEL_ONDER[taal]:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in (
                    "Geen recept gekoppeld",
                    "Geen wijzigingen",
                    "Bewerken",
                    "Dupliceren",
                    "Geschiedenis",
                ):
                    self.assertNotIn(nl, html, (taal, nl))
