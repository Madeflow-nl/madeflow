"""De receptenlijst in de backoffice in vier talen (BO07T001 en verder).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Receptnamen en categorienamen zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from recipes.models import Recipe

H = "‑"

# Per taal: teksten die het template zelf toont (platformtekst).
LIJST = {
    "nl": (
        "+ Nieuw recept",
        "Gekoppeld <span",
        "Archief",
        "Zoeken...",
        "Opbrengst",
        "Allerg.",
        "Ing.",
        "Aangepast",
        "Geen categorie",
        "Categorie kiezen",
        "Dupliceren",
        "nieuw" + H + "oud",
        "veel" + H + "weinig",
    ),
    "en": (
        "+ New recipe",
        "Linked <span",
        "Archive",
        "Search...",
        "Yield",
        "Allerg.",
        "Ingr.",
        "Modified",
        "No category",
        "Choose category",
        "Duplicate",
        "new" + H + "old",
        "many" + H + "few",
    ),
    "de": (
        "+ Neues Rezept",
        "Verknüpft <span",
        "Archiv",
        "Suchen...",
        "Ertrag",
        "Allerg.",
        "Zut.",
        "Geändert",
        "Keine Kategorie",
        "Kategorie wählen",
        "Duplizieren",
        "neu" + H + "alt",
        "viele" + H + "wenige",
    ),
    "fr": (
        "+ Nouvelle recette",
        "Liées <span",
        "Archivés",
        "Rechercher...",
        "Rendement",
        "Allerg.",
        "Ingr.",
        "Modifié",
        "Aucune catégorie",
        "Choisir une catégorie",
        "Dupliquer",
        "récent" + H + "ancien",
        "beaucoup" + H + "peu",
    ),
}
# Alpine-zinnen met plaatshouder, zoals ze in de pagina staan.
ZINNEN = {
    "nl": (
        "%(aantal)s totaal",
        "%(aantal)s recept",
        "%(aantal)s recepten",
        "%(aantal)s ingrediënten nog te controleren - klik om op te lossen",
    ),
    "en": (
        "%(aantal)s in total",
        "%(aantal)s recipe",
        "%(aantal)s recipes",
        "%(aantal)s ingredients still to be checked - click to resolve",
    ),
    "de": (
        "%(aantal)s insgesamt",
        "%(aantal)s Rezept",
        "%(aantal)s Rezepte",
        "%(aantal)s Zutaten noch zu prüfen - zum Beheben klicken",
    ),
    "fr": (
        "%(aantal)s au total",
        "%(aantal)s recette",
        "%(aantal)s recettes",
        "%(aantal)s ingrédients à vérifier - cliquez pour résoudre",
    ),
}
PANEEL = {
    "nl": (
        "Allergenen controleren",
        "Deze ingredienten zijn nog niet allergeen-gecontroleerd.",
        "Alles gecontroleerd.",
        "Geen allergeen (gecontroleerd)",
        "Alle resterende als gecontroleerd-vrij",
        "Allergenen invullen in Ingredienten-beheer",
    ),
    "en": (
        "Check allergens",
        "These ingredients have not been checked for allergens yet.",
        "Everything checked.",
        "No allergen (checked)",
        "All remaining as checked, allergen-free",
        "Enter allergens in ingredient management",
    ),
    "de": (
        "Allergene prüfen",
        "Diese Zutaten wurden noch nicht auf Allergene geprüft.",
        "Alles geprüft.",
        "Kein Allergen (geprüft)",
        "Alle übrigen als geprüft allergenfrei",
        "Allergene in der Zutatenverwaltung eintragen",
    ),
    "fr": (
        "Vérifier les allergènes",
        "Ces ingrédients n’ont pas encore été vérifiés pour les allergènes.",
        "Tout est vérifié.",
        "Aucun allergène (vérifié)",
        "Tous les restants comme vérifiés sans allergène",
        "Renseigner les allergènes dans la gestion des ingrédients",
    ),
}
NEDERLANDS = (
    "Nieuw recept",
    "Geen categorie",
    "Categorie kiezen",
    "Allergenen controleren",
    "Alles gecontroleerd",
    "nog te controleren",
)
ARCHIEF = {
    "nl": ("Gearchiveerd", "Terugzetten", "1 recept"),
    "en": ("Archived", "Restore", "1 recipe"),
    "de": ("Archiviert", "Wiederherstellen", "1 Rezept"),
    "fr": ("Archivé", "Restaurer", "1 recette"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ReceptenlijstTaalTests(BestellingTaalTestCase):
    def _html(self, taal: str, archief: bool = False) -> str:
        url = reverse("recipes:recipe_list") + ("?archived=1" if archief else "")
        # escapejs schrijft een streepje in Alpine-zinnen als -; terug naar het teken.
        return self.pagina(taal, url).replace("\\u002D", "-")

    def test_kop_tabs_en_kolommen_per_taal(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Focaccia Proef")
        for taal, teksten in LIJST.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Focaccia Proef", html)
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_alpinezinnen_hebben_hun_plaatshouder(self) -> None:
        for taal, zinnen in ZINNEN.items():
            html = self._html(taal)
            for zin in zinnen:
                self.assertIn(zin, html, (taal, zin))

    def test_allergeenpaneel_per_taal(self) -> None:
        for taal, teksten in PANEEL.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_archief_per_taal(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Oud brood", is_active=False)
        for taal, teksten in ARCHIEF.items():
            html = self._html(taal, archief=True)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Oud brood", html)
            if taal != "nl":
                for nl in ("Gearchiveerd", "Terugzetten"):
                    self.assertNotIn(nl, html, (taal, nl))
