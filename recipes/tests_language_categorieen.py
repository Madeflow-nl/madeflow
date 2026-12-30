"""Receptcategorieen in vier talen: zijpaneel en API-meldingen (BO07T026).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Categorienamen zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

import json
import re

from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from rest_framework.exceptions import ValidationError

from orders.tests_language_hulp import BestellingTaalTestCase
from recipes.models import Recipe, RecipeCategory
from recipes.serializers import CategoryCreateSerializer

PANEEL = {
    "nl": (
        "Nieuwe categorie",
        "Gekoppelde recepten",
        "Geen recepten gekoppeld",
        'placeholder="Bijv. Brood"',
        ">Volgorde<",
        ">Verwijderen<",
        "Volgorde: %(volgorde)s",
    ),
    "en": (
        "New category",
        "Linked recipes",
        "No recipes linked",
        'placeholder="E.g. Bread"',
        ">Order<",
        ">Delete<",
        "Order: %(volgorde)s",
    ),
    "de": (
        "Neue Kategorie",
        "Verknüpfte Rezepte",
        "Keine Rezepte verknüpft",
        'placeholder="Z. B. Brot"',
        ">Reihenfolge<",
        ">Löschen<",
        "Reihenfolge: %(volgorde)s",
    ),
    "fr": (
        "Nouvelle catégorie",
        "Recettes liées",
        "Aucune recette liée",
        'placeholder="Par ex. pain"',
        ">Ordre<",
        ">Supprimer<",
        "Ordre : %(volgorde)s",
    ),
}
NEDERLANDS = (
    "+ Nieuwe categorie",
    "Gekoppelde recepten",
    "Geen recepten gekoppeld",
    "Bijv. Brood",
    ">Volgorde<",
    "Volgorde: ",
)
MELDINGEN = {
    "nl": (
        "Categorie niet gevonden",
        "Er bestaat al een categorie met deze naam",
        "Kan niet verwijderen: 1 actief(ve) recept(en) gekoppeld",
        "Categorienaam is verplicht",
    ),
    "en": (
        "Category not found",
        "A category with this name already exists",
        "Cannot delete: 1 active recipe(s) linked",
        "Category name is required",
    ),
    "de": (
        "Kategorie nicht gefunden",
        "Es gibt bereits eine Kategorie mit diesem Namen",
        "Löschen nicht möglich: 1 aktive(s) Rezept(e) verknüpft",
        "Der Kategoriename ist erforderlich",
    ),
    "fr": (
        "Catégorie introuvable",
        "Une catégorie portant ce nom existe déjà",
        "Suppression impossible : 1 recette(s) active(s) liée(s)",
        "Le nom de la catégorie est obligatoire",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ReceptcategorieenTaalTests(BestellingTaalTestCase):
    def test_zijpaneel_per_taal(self) -> None:
        url = reverse("core:settings_tab", kwargs={"tab": "receptcategorieen"})
        for taal, teksten in PANEEL.items():
            html = self.pagina(taal, url).replace("\\u002D", "-")
            html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def _post(self, taal: str, url: str, data: dict[str, object] | None = None) -> dict[str, str]:
        antwoord = self.client_voor(taal).post(
            url, data=json.dumps(data or {}), content_type="application/json"
        )
        return antwoord.json()  # type: ignore[no-any-return]

    def test_api_meldingen_per_taal(self) -> None:
        categorie = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        Recipe.objects.create(tenant=self.tenant, name="Proefbrood", category=categorie)
        for taal, (niet_gevonden, bestaat, gekoppeld, verplicht) in MELDINGEN.items():
            weg = self._post(taal, reverse("recipes:api_category_update", args=[999999]), {})
            self.assertEqual(weg["error"], niet_gevonden, taal)
            dubbel = self._post(taal, reverse("recipes:api_category_create"), {"name": "brood"})
            self.assertEqual(dubbel["error"], bestaat, taal)
            vast = self._post(taal, reverse("recipes:api_category_delete", args=[categorie.pk]))
            self.assertEqual(vast["error"], gekoppeld, taal)
            with translation.override(taal):
                with self.assertRaises(ValidationError) as fout:
                    CategoryCreateSerializer().validate_name("  ")
            self.assertEqual(str(fout.exception.detail[0]), verplicht, taal)
