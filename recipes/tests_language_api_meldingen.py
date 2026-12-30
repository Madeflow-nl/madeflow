"""API-meldingen van recepten en ingredienten in vier talen (BO07T028 en verder).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling. Recept- en
ingredientnamen zijn eigen inhoud. De Engelstalige technische meldingen (zoals
"Recipe not found") zijn bewust niet vertaald.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import translation
from rest_framework.exceptions import ValidationError

from orders.tests_language_hulp import BestellingTaalTestCase
from recipes.models import Recipe
from recipes.serializers import (
    BasisdeegLinkSerializer,
    IngredientCreateSerializer,
    RecipeCreateSerializer,
    RecipeProductionUpdateSerializer,
)
from recipes.serializers.recipe_crud import _validate_components_depth
from recipes.services.recipe_create import MAX_NESTING_DEPTH

NIET_GEVONDEN = {
    "nl": "Recept niet gevonden",
    "en": "Recipe not found",
    "de": "Rezept nicht gefunden",
    "fr": "Recette introuvable",
}
BRON = {
    "nl": "Bron-recept niet gevonden",
    "en": "Source recipe not found",
    "de": "Quellrezept nicht gefunden",
    "fr": "Recette source introuvable",
}
QUANTITY = {
    "nl": ("Ongeldige quantity", "quantity moet > 0 zijn"),
    "en": ("Invalid quantity", "quantity must be > 0"),
    "de": ("Ungültige Menge (quantity)", "quantity muss > 0 sein"),
    "fr": ("Quantité (quantity) invalide", "quantity doit être > 0"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ApiMeldingenTaalTests(BestellingTaalTestCase):
    def _fout(
        self, taal: str, methode: str, url: str, data: dict[str, object] | None = None
    ) -> str:
        client = self.client_voor(taal)
        if methode == "post":
            antwoord = client.post(
                url, data=json.dumps(data or {}), content_type="application/json"
            )
        else:
            antwoord = client.get(url)
        return str(antwoord.json()["error"])

    def test_recept_niet_gevonden_per_taal(self) -> None:
        url = reverse("recipes:api_recipe_allergen_status", args=[999999])
        for taal, tekst in NIET_GEVONDEN.items():
            self.assertEqual(self._fout(taal, "get", url), tekst, taal)

    def test_bron_recept_niet_gevonden_per_taal(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Proefbrood")
        url = reverse("recipes:api_recipe_link_basisdeeg", args=[recept.pk])
        for taal, tekst in BRON.items():
            fout = self._fout(taal, "post", url, {"source_recipe_id": 999999})
            self.assertEqual(fout, tekst, taal)

    def test_quantity_meldingen_per_taal(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Proefbrood")
        basis = reverse("recipes:api_recipe_calculate_by_id", args=[recept.pk])
        for taal, (ongeldig, positief) in QUANTITY.items():
            self.assertEqual(self._fout(taal, "get", basis + "?quantity=abc"), ongeldig, taal)
            self.assertEqual(self._fout(taal, "get", basis + "?quantity=0"), positief, taal)


def _melding(aanroep: Callable[[], object], taal: str) -> str:
    """De eerste foutmelding van een serializer-controle in de gegeven taal."""
    with translation.override(taal):
        try:
            aanroep()
        except ValidationError as fout:
            detail = fout.detail
            if isinstance(detail, dict):
                detail = next(iter(detail.values()))
            if isinstance(detail, list):
                detail = detail[0]
            return str(detail)
    raise AssertionError("geen ValidationError")


SERIALIZERS = {
    "nl": (
        "Ingredientnaam is verplicht",
        "Ongeldige allergeencodes: xx",
        "Receptnaam is verplicht",
        "Ongeldige waarde",
        "Minimaal 1 veld vereist (productie of voorraad).",
        "Onbekend veld: final_weight. Recept is intussen gewijzigd - herlaad de pagina",
        "Percentage is verplicht bij percentage-modus.",
        "Recept-nesting te diep (max 5 niveaus)",
    ),
    "en": (
        "Ingredient name is required",
        "Invalid allergen codes: xx",
        "Recipe name is required",
        "Invalid value",
        "At least 1 field required (production or stock).",
        "Onbekend veld: final_weight. The recipe has been changed in the meantime - reload the page",
        "Percentage is required in percentage mode.",
        "Recipe nesting too deep (max 5 levels)",
    ),
    "de": (
        "Der Name der Zutat ist erforderlich",
        "Ungültige Allergencodes: xx",
        "Der Rezeptname ist erforderlich",
        "Ungültiger Wert",
        "Mindestens 1 Feld erforderlich (Produktion oder Bestand).",
        "Onbekend veld: final_weight. Das Rezept wurde inzwischen geändert - lade die Seite neu",
        "Im Prozentmodus ist ein Prozentwert erforderlich.",
        "Rezeptverschachtelung zu tief (max. 5 Ebenen)",
    ),
    "fr": (
        "Le nom de l’ingrédient est obligatoire",
        "Codes d’allergènes invalides : xx",
        "Le nom de la recette est obligatoire",
        "Valeur invalide",
        "Au moins 1 champ requis (production ou stock).",
        "Onbekend veld: final_weight. La recette a été modifiée entre-temps - rechargez la page",
        "Le pourcentage est obligatoire en mode pourcentage.",
        "Imbrication de recettes trop profonde (max. 5 niveaux)",
    ),
}


class SerializerMeldingenTaalTests(SimpleTestCase):
    def test_serializermeldingen_per_taal(self) -> None:
        diep: list[dict[str, Any]] = [{"new_recipe": {"components": []}}]
        for _ in range(MAX_NESTING_DEPTH + 1):
            diep = [{"new_recipe": {"components": diep}}]
        for taal, verwacht in SERIALIZERS.items():
            gevonden = (
                _melding(lambda: IngredientCreateSerializer().validate_name("  "), taal),
                _melding(lambda: IngredientCreateSerializer().validate_allergens(["xx"]), taal),
                _melding(lambda: RecipeCreateSerializer().validate_name("  "), taal),
                _melding(lambda: RecipeCreateSerializer().validate_production_loss("abc"), taal),
                _melding(lambda: RecipeProductionUpdateSerializer().validate({}), taal),
                _melding(
                    # R16e: een stuksgewicht van een oud open scherm is een onbekend veld.
                    lambda: RecipeProductionUpdateSerializer(data={"final_weight": "1"}).is_valid(
                        raise_exception=True
                    ),
                    taal,
                ),
                _melding(lambda: BasisdeegLinkSerializer().validate({"mode": "percentage"}), taal),
                _melding(lambda: _validate_components_depth(diep), taal),
            )
            self.assertEqual(gevonden, verwacht, taal)
