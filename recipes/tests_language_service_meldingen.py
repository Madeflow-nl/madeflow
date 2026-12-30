"""Meldingen van de receptservices in vier talen (BO07T030 en BO07T031).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling. Recept- en
ingredientnamen zijn eigen inhoud.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import translation

from core.test_base import TwoTenantTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.services.batch_yield import derive_final_weight
from recipes.services.ingredient_crud import update_ingredient
from recipes.services.recipe_basisdeeg import (
    _validate_no_circular_reference,
    _validate_no_existing_basisdeeg,
    ontkoppel_basisdeeg,
)
from recipes.services.recipe_create import (
    MAX_NESTING_DEPTH,
    ComponentInput,
    IngredientInput,
    _check_descendants,
    _validate_basisdeeg_constraints,
    _validate_flour_percentages,
)

TALEN = ("nl", "en", "de", "fr")

BASISDEEG = {
    "nl": (
        "Een recept kan niet aan zichzelf gekoppeld worden.",
        "Recept 'Proefbrood' heeft al een basisdeeg-koppeling.",
        "Recept 'Kind' heeft geen basisdeeg om te ontkoppelen.",
        "Circulaire referentie: 'Bron' verwijst al (direct of indirect) naar 'Kind'.",
    ),
    "en": (
        "A recipe cannot be linked to itself.",
        "Recipe 'Proefbrood' already has a base dough link.",
        "Recipe 'Kind' has no base dough to unlink.",
        "Circular reference: 'Bron' already refers (directly or indirectly) to 'Kind'.",
    ),
    "de": (
        "Ein Rezept kann nicht mit sich selbst verknüpft werden.",
        "Das Rezept 'Proefbrood' hat bereits eine Grundteig-Verknüpfung.",
        "Das Rezept 'Kind' hat keinen Grundteig, dessen Verknüpfung gelöst werden könnte.",
        "Zirkelbezug: 'Bron' verweist bereits (direkt oder indirekt) auf 'Kind'.",
    ),
    "fr": (
        "Une recette ne peut pas être associée à elle-même.",
        "La recette 'Proefbrood' a déjà une association de pâte de base.",
        "La recette 'Kind' n’a pas de pâte de base à dissocier.",
        "Référence circulaire : 'Bron' renvoie déjà (directement ou indirectement) à 'Kind'.",
    ),
}
STRUCTUUR = {
    "nl": (
        "Batch-opbrengst (default_quantity) moet minimaal 1 zijn.",
        "Batch-invoer vereist getypte grammen; dit recept heeft geen gram-regels.",
        "Bloem-percentages moeten optellen tot 100%, nu 50%",
        "Een recept mag maximaal één basisdeeg-compositie hebben.",
        "Bestaande cyclus in de recept-boom gevonden bij recept {id}",
        "Recept-boom dieper dan de limiet (max 5 niveaus)",
        "Er bestaat al een ingredient met deze naam",
    ),
    "en": (
        "Batch yield (default_quantity) must be at least 1.",
        "Batch entry requires typed grams; this recipe has no gram lines.",
        "Flour percentages must add up to 100%, now 50%",
        "A recipe may have at most one base dough composition.",
        "Existing cycle found in the recipe tree at recipe {id}",
        "Recipe tree deeper than the limit (max 5 levels)",
        "An ingredient with this name already exists",
    ),
    "de": (
        "Der Chargenertrag (default_quantity) muss mindestens 1 sein.",
        "Die Chargeneingabe erfordert eingegebene Gramm; dieses Rezept hat keine Grammzeilen.",
        "Die Mehlprozente müssen zusammen 100 % ergeben, jetzt 50 %",
        "Ein Rezept darf höchstens eine Grundteig-Zusammensetzung haben.",
        "Bestehender Zyklus im Rezeptbaum bei Rezept {id} gefunden",
        "Rezeptbaum tiefer als das Limit (max. 5 Ebenen)",
        "Es gibt bereits eine Zutat mit diesem Namen",
    ),
    "fr": (
        "Le rendement de la fournée (default_quantity) doit être d’au moins 1.",
        "La saisie par fournée exige des grammes saisis ; cette recette n’a pas de lignes en grammes.",
        "Les pourcentages de farine doivent totaliser 100 %, actuellement 50 %",
        "Une recette ne peut avoir qu’une seule composition de pâte de base.",
        "Cycle existant trouvé dans l’arbre des recettes à la recette {id}",
        "Arbre des recettes plus profond que la limite (max. 5 niveaux)",
        "Un ingrédient portant ce nom existe déjà",
    ),
}


def _melding(aanroep: Callable[[], object], taal: str) -> str:
    with translation.override(taal):
        try:
            aanroep()
        except Exception as fout:  # noqa: BLE001
            if isinstance(fout, ValidationError):
                return str(fout.messages[0])
            return str(fout)
    raise AssertionError("geen fout")


class ServiceMeldingenTaalTests(TwoTenantTestCase):
    def test_basisdeeg_meldingen_per_taal(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Proefbrood")
        bron = Recipe.objects.create(tenant=self.tenant, name="Bron")
        schoon = Recipe.objects.create(tenant=self.tenant, name="Kind")
        RecipeComposition.objects.create(
            parent_recipe=recept, child_recipe=bron, role=ComponentRole.BASISDEEG
        )
        RecipeComposition.objects.create(
            parent_recipe=bron, child_recipe=schoon, role=ComponentRole.VOORBEREIDING
        )
        for taal in TALEN:
            gevonden = (
                _melding(lambda: _validate_no_circular_reference(recept, recept), taal),
                _melding(lambda: _validate_no_existing_basisdeeg(recept), taal),
                _melding(lambda: ontkoppel_basisdeeg(recipe=schoon), taal),
                _melding(lambda: _validate_no_circular_reference(schoon, bron), taal),
            )
            self.assertEqual(gevonden, BASISDEEG[taal], taal)

    def test_structuurmeldingen_per_taal(self) -> None:
        leeg = Recipe.objects.create(tenant=self.tenant, name="Leeg", default_quantity=0)
        zonder_gram = Recipe.objects.create(tenant=self.tenant, name="Zonder", default_quantity=2)
        eerste = Ingredient.objects.create(tenant=self.tenant, name="Bloem")
        tweede = Ingredient.objects.create(tenant=self.tenant, name="Meel")
        dubbel = [ComponentInput(role="basisdeeg"), ComponentInput(role="basisdeeg")]
        bloem = [
            IngredientInput("Bloem", percentage=Decimal("50"), input_mode="pct", is_flour=True)
        ]
        for taal in TALEN:
            verwacht = STRUCTUUR[taal]
            gevonden = (
                _melding(lambda: derive_final_weight(leeg), taal),
                _melding(lambda: derive_final_weight(zonder_gram), taal),
                _melding(lambda: _validate_flour_percentages(bloem), taal),
                _melding(lambda: _validate_basisdeeg_constraints(None, dubbel), taal),
                _melding(lambda: _check_descendants(1, leeg, frozenset({leeg.pk})), taal),
                _melding(
                    lambda: _check_descendants(
                        1, leeg, frozenset(range(100, 100 + MAX_NESTING_DEPTH + 2))
                    ),
                    taal,
                ),
                _melding(lambda: update_ingredient(eerste, self.tenant, name=tweede.name), taal),
            )
            self.assertEqual(gevonden, tuple(t.format(id=leeg.pk) for t in verwacht), taal)
