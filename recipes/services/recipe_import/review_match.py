"""Match-helpers voor de review: de inhoud-toets bij een naam-treffer + de "waar lijkt dit
op"-verrijking.

Afgesplitst van `review.py` (ADR-0007 size-backstop). Pure functies + één gebatchte query;
de buitendeur/tenant-scoping leeft in `review.build_review` (de recepten komen uit
`_existing_recipes`, for_tenant + is_active). Een naam-match op een GEDEFINIEERD subrecept
moet ook qua inhoud kloppen, anders koppelt de bakker zijn import aan een vreemd recept.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from recipes.models import RecipeIngredient
from recipes.services.recipe_import import structure_match
from recipes.services.recipe_import.match import normalize_name


def existing_recipe_ingredients(existing_recipes: list[dict[str, Any]]) -> dict[int, list[str]]:
    """Display-namen van de ingredienten per bestaand recept (één gebatchte query), voor de
    inhoud-toets bij een naam-match én de "waar lijkt dit op"-weergave. Leeg -> geen query.
    Tenant-veilig: de recepten komen uit `_existing_recipes` (for_tenant + is_active)."""
    recipe_ids = [r["recipe_id"] for r in existing_recipes]
    if not recipe_ids:
        return {}
    out: dict[int, list[str]] = {}
    for rid, name in (
        RecipeIngredient.objects.filter(recipe_id__in=recipe_ids)
        .order_by("display_order")
        .values_list("recipe_id", "ingredient__name")
    ):
        out.setdefault(rid, []).append(name)
    return out


def match_suggestion_for(
    match: dict[str, Any],
    component: dict[str, Any] | None,
    existing_ings_by_id: dict[int, list[str]],
) -> dict[str, Any] | None:
    """Bouw de match-suggestie voor een naam-treffer, met fail-closed inhoud-toets.

    Een ONGEDEFINIEERDE child (geen eigen ingredienten) heeft niets te vergelijken en niets
    te verliezen bij koppelen -> de kale naam-match blijft staan. Een GEDEFINIEERDE child
    (eigen ingredienten, zoals de geimporteerde Soaker) moet ook qua INHOUD overeenkomen,
    anders koppelt de bakker zijn import aan een vreemd recept en gooit confirm zijn inhoud
    weg. Onder de overlap-drempel: geen suggestie (None) - de handmatige koppel-picker blijft
    als bewuste uitweg. Boven: verrijk met de bestaande ingredienten + de gedeelde namen,
    zodat de bakker ZIET waar het op lijkt voor hij koppelt."""
    if component is None:
        return match  # ongedefinieerd: niets te vergelijken, koppelen verliest niets
    import_names = [str(ing.get("ingredient_name", "")) for ing in component.get("ingredients", [])]
    if not import_names:
        return match
    existing_names = existing_ings_by_id.get(match["recipe_id"], [])
    overlap = _content_overlap(import_names, existing_names)
    if overlap is None:
        return None  # fail-closed: naam matcht, inhoud niet -> geen blinde koppel-suggestie
    return {**match, **overlap}


def _content_overlap(import_names: list[str], existing_names: list[str]) -> dict[str, Any] | None:
    """Inhoud-overlap tussen een geimporteerd subrecept en een bestaand recept op
    genormaliseerde ingredient-naam. None onder `CHILD_OVERLAP_MIN` (te weinig gelijkenis,
    fail-closed). Anders de bestaande ingredient-lijst (display) + de gedeelde namen voor de
    weergave. Dezelfde drempel als de structuur-match, zodat "gelijk" overal hetzelfde betekent."""
    existing_by_norm = {normalize_name(n): n for n in existing_names if n}
    import_norms = {normalize_name(n) for n in import_names if n}
    if not existing_by_norm:
        return None
    shared = [display for norm, display in existing_by_norm.items() if norm in import_norms]
    overlap = Decimal(len(shared)) / Decimal(len(existing_by_norm))
    if overlap < structure_match.CHILD_OVERLAP_MIN:
        return None
    return {"ingredients": list(existing_names), "shared": shared}
