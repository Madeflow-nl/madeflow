"""De oude schrijfweg van de structuuropslag, alleen voor een deeg dat niet eenduidig is
(COMMIT_R6e, tot de omzetting per vorm, COMMIT_R7c).

``pas_toe`` rekent met één getal per regel volgens de rekenwijze. Een deeg zonder vastgelegde
rekenwijze waarvan ook de invoer niet zegt of het een procent- of gramdeeg is (percentages zonder
eigen meel, zoals een procentkoppel naast alleen gramregels), kan dat niet: daar raadt de motor
nog (het vangnet). Zo'n deeg bewaart tot R7c (omzetting per vorm) zoals voorheen; de meting
``recept_rekenweg meet`` telt ze (vangnet).

# audit: geen gebruikersactie - onderdeel van update_recipe_structure, die zelf logt
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from recipes.services.batch_yield import derive_final_weight
from recipes.services.calc.batch_vullen import ververs_batch_g
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.calc.vaste_gewichten import vul_vaste_gewichten
from recipes.services.recipe_create import _compute_flour_grams
from recipes.services.recipe_update import _recreate_components, _recreate_ingredients
from recipes.services.variantgewicht import deeg_voor_opslag, leg_variantgewicht_vast

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe
    from recipes.services.recipe_create import ComponentInput, IngredientInput


def schrijf_oude_weg(
    recipe: Recipe,
    tenant: Tenant,
    ingredient_inputs: list[IngredientInput],
    component_inputs: list[ComponentInput],
    al_gekoppeld: set[int],
    vorige_vlaggen: dict[int, bool],
    *,
    alles_afleiden: bool = False,
) -> None:
    """Regels en koppels zoals vóór R6e: vaste gewichten omrekenen, het verschil schrijven, het
    stuk bij per batch afleiden, de rekenwijze vastleggen en het variantgewicht bijwerken. Het
    scherm rekent sinds R5 op ``batch_g``: die volgt de opgeslagen getallen."""
    # audit: geen gebruikersactie - onderdeel van update_recipe_structure, die zelf logt
    deeg_voor = deeg_voor_opslag(recipe)
    flour_grams = _compute_flour_grams(tenant, ingredient_inputs)
    vul_vaste_gewichten(recipe, ingredient_inputs, component_inputs, flour_grams)
    _recreate_ingredients(recipe, tenant, ingredient_inputs, flour_grams)
    _recreate_components(
        recipe,
        tenant,
        component_inputs,
        flour_grams,
        al_gekoppeld,
        weiger_zonder_hoeveelheid=False,
        vorige_vlaggen=vorige_vlaggen,
        alles_afleiden=alles_afleiden,
    )
    if recipe.batch_invoer:
        recipe.final_weight = derive_final_weight(recipe)
        recipe.save(update_fields=["final_weight", "updated_at"])
    leg_rekenwijze_vast(recipe)
    leg_variantgewicht_vast(recipe, deeg_voor)
    ververs_batch_g(recipe)
    # Na het bewerken niet eenduidig: om met de regel van zijn vorm (R7c); vorm 7 weigert.
    from recipes.services.omzetting_per_vorm import maak_eenduidig

    maak_eenduidig(recipe)
