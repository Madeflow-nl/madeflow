"""Recipe structure-update service (wizard pad).

Wijzigt ALLEEN structurele velden: naam, input_mode, notes, prep_time_hours,
categorie, ingredients, components, preparation_steps. Productie-velden
(final_weight, production_loss, bake_loss, default_quantity) blijven
ongewijzigd - daarvoor bestaat update_recipe_production().

Enige uitzondering: bij batch-invoer is final_weight geen invoer maar een
afgeleide van de getypte grammen. De herafleiding hier is dus een GEVOLG van
de structuur-wijziging (de grammen zijn het anker), geen productie-veld-input;
de laag-scheiding blijft intact en de formule blijft in derive_final_weight.

Dit is een vervanging van het onvoorwaardelijke delete+recreate gedrag uit
update_recipe() dat productie-velden per ongeluk overschreef.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.logging import get_logger
from core.models import Tenant
from core.services.activity_log import log_activity
from recipes.models import Recipe
from recipes.services.calc.pas_toe.opslag import NietEenduidig, sla_structuur_op
from recipes.services.productgewicht import afleidstand, zet_productgewichten
from recipes.services.recipe_components_normalize import normalize_components
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    _resolve_category,
    _validate_basisdeeg_constraints,
    _validate_flour_percentages,
    controleer_naam_vrij,
    enforce_nesting_depth_cap,
    save_preparation_steps,
    validate_no_circular_ref,
)
from recipes.services.recipe_update import (
    _update_modified_children,
    _weiger_nieuwe_koppeling_zonder_hoeveelheid,
    gekoppelde_subrecepten,
    structuur_ongewijzigd,
    vorige_hoofddeegvlaggen,
)
from recipes.services.structuur_oude_weg import schrijf_oude_weg

logger = get_logger(__name__)


def _update_structure_fields(
    recipe: Recipe,
    tenant: Tenant,
    name: str,
    notes: str,
    input_mode: str,
    prep_time_hours: int | None,
    category_id: int | None,
    category_name: str | None,
    clear_category: bool,
) -> None:
    """Update structurele scalaire velden op het recept.

    Raakt GEEN productie-velden (final_weight, production_loss, bake_loss,
    default_quantity) — die zijn exclusief voor update_recipe_production().
    """
    if name != recipe.name:
        controleer_naam_vrij(tenant, name, behalve_pk=recipe.pk)
    voor = (
        recipe.name,
        recipe.notes,
        recipe.input_mode,
        recipe.prep_time_hours,
        recipe.category_id,
    )
    recipe.name = name
    recipe.notes = notes
    recipe.input_mode = input_mode
    recipe.prep_time_hours = prep_time_hours

    if clear_category:
        recipe.category = None
    elif category_id is not None or category_name is not None:
        recipe.category = _resolve_category(tenant, category_id, category_name)

    na = (recipe.name, recipe.notes, recipe.input_mode, recipe.prep_time_hours, recipe.category_id)
    if na == voor:
        return  # G8: niets veranderd, ook updated_at niet (R12a)
    recipe.save(
        update_fields=[
            "name",
            "notes",
            "input_mode",
            "prep_time_hours",
            "category",
            "updated_at",
        ]
    )


def _invoerstand(
    recipe: Recipe, component_inputs: list[ComponentInput] | None, input_mode: str
) -> str:
    """De invoerstand die de opslag bewaart: bij een variant op een basisdeeg wat er stond."""
    is_variant = any(
        c.role == "basisdeeg" and c.percentage is None and c.amount_grams is None
        for c in component_inputs or []
    )
    return recipe.input_mode if is_variant else input_mode


def _schrijf_structuur(
    recipe: Recipe,
    tenant: Tenant,
    ingredient_inputs: list[IngredientInput],
    component_inputs: list[ComponentInput],
    *,
    weiger_zonder_hoeveelheid: bool,
    ook_ongewijzigd: bool,
) -> None:
    """Regels en koppelingen via pas_toe (ADR-0028): de invoer wordt een lijst wijzigingen, de
    regeltabel rekent, ``schrijf_vorm`` bewaart alleen het verschil. Een procentregel bewaart geen
    gram meer (P1). Beschrijft de invoer wat er al staat, dan wordt niets geschreven (G8). Een
    deeg dat niet eenduidig is, gaat tot R7c de oude weg."""
    al_gekoppeld = gekoppelde_subrecepten(recipe)
    vorige_vlaggen = vorige_hoofddeegvlaggen(recipe)
    componenten = normalize_components(component_inputs, tenant)
    enforce_nesting_depth_cap(componenten)
    for comp in componenten:
        if comp.child_recipe_id:
            validate_no_circular_ref(recipe.pk, comp.child_recipe_id, tenant)
    if weiger_zonder_hoeveelheid:
        _weiger_nieuwe_koppeling_zonder_hoeveelheid(componenten, al_gekoppeld, tenant)
    if not ook_ongewijzigd and structuur_ongewijzigd(
        recipe, tenant, ingredient_inputs, componenten
    ):
        return
    try:
        sla_structuur_op(
            recipe,
            tenant,
            ingredient_inputs,
            componenten,
            vorige_vlaggen,
            alles_afleiden=ook_ongewijzigd,
        )
    except NietEenduidig:
        schrijf_oude_weg(
            recipe,
            tenant,
            ingredient_inputs,
            componenten,
            al_gekoppeld,
            vorige_vlaggen,
            alles_afleiden=ook_ongewijzigd,
        )
    recipe.refresh_from_db()


def _kindregels_eerst(
    recipe: Recipe, tenant: Tenant, kinderen: list[dict[str, Any]], *, gedeeld: bool
) -> list[dict[str, Any]]:
    """V-kindregel (R6f): de subrecepten die al gekoppeld waren eerst, zodat hun koppel in gram
    meegroeit; het percentage dat het scherm daarna voor dat koppel stuurt, is dan gelijk (G8).
    Geeft de subrecepten die in deze opslag pas gekoppeld worden (die komen na de structuur)."""
    al = set(recipe.components.values_list("child_recipe_id", flat=True))
    eerst = [c for c in kinderen if c["recipe_id"] in al]
    if eerst:
        _update_modified_children(recipe, tenant, eerst, gedeeld_toegestaan=gedeeld)
        recipe.refresh_from_db()
    return [c for c in kinderen if c["recipe_id"] not in al]


def update_recipe_structure(
    recipe: Recipe,
    tenant: Tenant,
    name: str,
    ingredient_inputs: list[IngredientInput] | None = None,
    component_inputs: list[ComponentInput] | None = None,
    notes: str = "",
    input_mode: str = "gram",
    prep_time_hours: int | None = None,
    category_id: int | None = None,
    category_name: str | None = None,
    clear_category: bool = False,
    modified_child_recipes: list[dict[str, Any]] | None = None,
    preparation_steps: list[dict[str, Any]] | None = None,
    actor: Any = None,
    request: Any = None,
    loaded_updated_at: datetime | None = None,
    weiger_zonder_hoeveelheid: bool = False,
    ook_ongewijzigd: bool = False,
    producten_volgen: bool = True,
    gedeelde_kinderen: bool = False,
) -> Recipe:
    """Update alleen de structurele velden van een recept.

    Wist + recreëert ingredients en compositions. Productie-velden blijven
    ongewijzigd, met een uitzondering: bij ``batch_invoer`` wordt
    ``final_weight`` na de save herafgeleid uit de nieuwe grammen (gevolg van
    de structuur-wijziging, geen productie-input; zie module-docstring).
    Schrijft een ActivityLog-regel (betekenisvolle
    gebruikersactie); ``actor``/``request`` zijn optioneel zodat bestaande
    callers blijven werken (None = systeem-actie).

    Stale-write-guard (service-vangnet, ADR-0002 twee lagen):
    ``loaded_updated_at`` is verplicht en moet minstens zo nieuw zijn als de
    huidige DB-stand; anders fail-closed weigeren. De buitendeur (serializer
    + 409 in de view) vangt het nette pad, dit vangnet de omzeilers.
    """
    if loaded_updated_at is None:
        raise ValidationError("Stale-write-guard: loaded_updated_at ontbreekt (fail-closed)")
    if loaded_updated_at < recipe.updated_at:
        raise ValidationError(_("Recept is intussen gewijzigd - herlaad de pagina"))

    _validate_basisdeeg_constraints(ingredient_inputs, component_inputs)

    if ingredient_inputs:
        _validate_flour_percentages(ingredient_inputs)

    # Een variant op een basisdeeg heeft geen eigen meel; het scherm stuurt daar altijd "gram",
    # ook als het recept in procenten staat. De invoerstand is geen rekenveld meer (ADR-0027) en
    # blijft bij een variant dus wat hij was.
    input_mode = _invoerstand(recipe, component_inputs, input_mode)

    with transaction.atomic():
        _update_structure_fields(
            recipe,
            tenant,
            name,
            notes,
            input_mode,
            prep_time_hours,
            category_id,
            category_name,
            clear_category,
        )

        # Niets meegestuurd (None en None): regels en koppelingen blijven onaangeroerd.
        vorig = afleidstand(recipe) if recipe.batch_invoer else None
        daarna = _kindregels_eerst(
            recipe, tenant, modified_child_recipes or [], gedeeld=gedeelde_kinderen
        )
        if ingredient_inputs is not None or component_inputs is not None:
            _schrijf_structuur(
                recipe,
                tenant,
                ingredient_inputs or [],
                component_inputs or [],
                weiger_zonder_hoeveelheid=weiger_zonder_hoeveelheid,
                ook_ongewijzigd=ook_ongewijzigd,
            )

        if daarna:
            # Een gedeeld subrecept alleen in een proef (``gedeelde_kinderen``, B8b).
            _update_modified_children(recipe, tenant, daarna, gedeeld_toegestaan=gedeelde_kinderen)

        if preparation_steps is not None:
            save_preparation_steps(recipe, preparation_steps)

        # Batch-invoer: het stuksgewicht volgt al in pas_toe (V-batch). Besluit 2a
        # (PLAN_RECEPT_STUK_OF_BATCH): het productgewicht volgt een wijziging mee, niet bij het
        # herstellen van een snapshot (``producten_volgen`` uit).
        if vorig is not None and producten_volgen:
            zet_productgewichten(recipe, vorig=vorig, actor=actor, request=request)

    log_activity(
        tenant=tenant,
        actor=actor,
        action="recipe_structure_updated",
        target_type="recipe",
        target_id=recipe.id,
        target_label=recipe.name,
        changes={
            "ingredients": len(ingredient_inputs or []),
            "components": len(component_inputs or []),
            "modified_children": len(modified_child_recipes or []),
        },
        request=request,
    )

    return recipe
