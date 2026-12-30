"""Calc-koppeling voor de review: een raw_parse-recept consistent doorrekenen.

Een EIGEN, dunne adapter `raw_parse -> RecipePayload` + de PURE gram-engine
(`calculate_components`). GEEN DB-lookups: raw_parse draagt alleen geparste namen,
geen Ingredient-ID's. Daarom NIET `compute_full_result` / `build_payload_from_dict`
- die doen `Ingredient.objects` op ID's (allergenen/nutritie/kosten) en zouden N+1
geven in de `build_review`-loop (zie Tripwire in PLAN_REVIEW_V2). We nemen alleen de
gram-reken + de bloem/voordeeg-aggregatie over (zoals `integrations._compute_flour_water`),
zonder de DB-laag.

De childs (voordegen) leven apart in `raw["components"]` en worden per naam aangereikt;
de gram-opbrengst per child wordt net zo bepaald als `confirm._to_components` (het hele
voordeeg gaat in het deeg dat het gebruikt - 2026-06-14), zodat de child-bloem in
de calc meerolt.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from itertools import count
from typing import Any

from recipes.constants import IngredientCategory
from recipes.services.calc.engine import calculate_components
from recipes.services.calc.types import (
    ComponentPayload,
    ComponentResult,
    IngredientPayload,
    RecipePayload,
)

_D0 = Decimal("0")
_D100 = Decimal("100")
_Q1 = Decimal("0.1")
# Referentie-deeggewicht voor een pct-only recept (geen grammen): de verhoudingen
# (voordeeg-%/hydratatie) zijn basis-onafhankelijk; de absolute grammen zijn dan referentie.
_NOMINAL_DOUGH = Decimal("1000")

# raw_parse-'role' -> engine-'category'. Alleen "vloeistof" stuurt de waterreken in de
# engine; de rest is cosmetisch (de engine leest 'category' verder niet).
_ROLE_CATEGORY: dict[str, str] = {
    "flour": IngredientCategory.BLOEM,
    "liquid": IngredientCategory.VLOEISTOF,
    "salt": IngredientCategory.ZOUT,
    "leaven": IngredientCategory.GIST_DESEM,
    "fat": IngredientCategory.VET,
    "inclusion": IngredientCategory.OVERIG,
    "other": IngredientCategory.OVERIG,
}


def compute(
    recipe_dict: dict[str, Any], children_by_name: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Draai de pure engine over één raw_parse-recept en geef de consistente waarden.

    Returnt per recept: `lines` (per-regel grammen + afgeleide bakkers-% t.o.v. de eigen
    bloem, uitgelijnd op de bron-ingredienten; None voor een regel die de engine oversloeg),
    `total_flour` (hoofddeeg + voordegen), `prefermented_pct` (voordeeg-bloem / totale bloem)
    en `hydration` (hoofddeeg-hydratatie uit de engine - ter info; de getoonde, weekwater-
    bewuste hydratatie blijft `review._hydration_view`).
    """
    payload = to_payload(recipe_dict, children_by_name)
    components = calculate_components(payload)
    root = next(c for c in components if c.depth == 0)
    total_flour, prefermented_flour = _flour_breakdown(components)

    prefermented_pct: float | None = None
    if prefermented_flour > _D0 and total_flour > _D0:
        prefermented_pct = float(
            (prefermented_flour / total_flour * _D100).quantize(_Q1, ROUND_HALF_UP)
        )

    return {
        "lines": _lines(root, len(recipe_dict.get("ingredients", []))),
        "total_flour": float(total_flour.quantize(_Q1, ROUND_HALF_UP)),
        "prefermented_pct": prefermented_pct,
        "hydration": float(root.hydration) if root.hydration is not None else None,
    }


def own_flour_grams(recipe_dict: dict[str, Any]) -> Decimal:
    """De eigen-bloem-basis van een recept (som van de gram-bloem) - dezelfde basis waar
    `compute` de per-regel bakkers-% tegen aflegt en waar een %-edit (COMMIT_2) de grammen
    uit herleidt. 0 = geen gram-bloem (pct-only recept)."""
    total = _D0
    for ing in recipe_dict.get("ingredients", []):
        if ing.get("is_flour"):
            grams = _to_decimal(ing.get("amount_grams"))
            if grams is not None:
                total += grams
    return total


def to_payload(
    recipe_dict: dict[str, Any], children_by_name: dict[str, dict[str, Any]]
) -> RecipePayload:
    """Zet een raw_parse-recept om naar een `RecipePayload` voor de engine (puur, geen DB).

    Gram-modus (er zijn grammen) -> `piece_weight` = de eigen gram-opbrengst, dus de engine
    rekent met schaal 1 en de grammen blijven de parse-waarheid. Pct-only -> een nominale
    bloembasis (de verhoudingen zijn basis-onafhankelijk).
    """
    ids = count()
    root_id = next(ids)
    ingredients = _ingredients(recipe_dict.get("ingredients", []))

    components: list[ComponentPayload] = []
    child_total = _D0
    for link in recipe_dict.get("components", []):
        built = _build_component(link, children_by_name, ids, frozenset())
        if built is not None:
            comp, child_yield = built
            components.append(comp)
            child_total += child_yield

    own_grams = sum((i.amount_grams or _D0 for i in ingredients), _D0) + child_total
    return RecipePayload(
        recipe_id=root_id,
        recipe_name=str(recipe_dict.get("name", "")),
        tenant_slug="",
        quantity=1,
        piece_weight=own_grams if own_grams > _D0 else _NOMINAL_DOUGH,
        production_loss=_D0,
        bake_loss=_D0,
        ingredients=ingredients,
        components=tuple(components),
    )


def _build_component(
    link: dict[str, Any],
    children_by_name: dict[str, dict[str, Any]],
    ids: Iterator[int],
    visited: frozenset[str],
) -> tuple[ComponentPayload, Decimal] | None:
    """Bouw een child-ComponentPayload + de gram-opbrengst; None als de child ontbreekt of
    al bezocht is (cyclus-vangnet in de opbouw - de engine heeft er zelf ook een)."""
    name = link.get("child_name")
    if not name:
        return None
    child = children_by_name.get(name)
    if child is None or name in visited:
        return None
    visited = visited | {name}

    rid = next(ids)
    ingredients = _ingredients(child.get("ingredients", []))
    sub: list[ComponentPayload] = []
    sub_yield = _D0
    for sublink in child.get("components", []):
        built = _build_component(sublink, children_by_name, ids, visited)
        if built is not None:
            comp, child_yield = built
            sub.append(comp)
            sub_yield += child_yield

    own_yield = sum((i.amount_grams or _D0 for i in ingredients), _D0) + sub_yield
    return (
        ComponentPayload(
            recipe_id=rid,
            recipe_name=name,
            # De parse zet component-links op role "voorbereiding" (prompt.py); dat is wat
            # de engine als voordeeg-bloem telt. Default eraan vasthouden.
            role=link.get("role") or "voorbereiding",
            percentage=None,
            amount_grams=own_yield if own_yield > _D0 else None,
            prep_time_hours=None,
            ingredients=ingredients,
            children=tuple(sub),
        ),
        own_yield,
    )


def _ingredients(raw_ingredients: list[dict[str, Any]]) -> tuple[IngredientPayload, ...]:
    """raw_parse-ingredienten -> `IngredientPayload`'s. `ingredient_id` = de bron-index
    (alleen om de engine-resultaten terug op de bron-regels te leggen; de calc gebruikt 'm
    niet). Grammen = de waarheid: zijn er grammen, dan valt % weg en draait de gram-modus
    (zoals `confirm._to_ingredient`)."""
    result: list[IngredientPayload] = []
    for idx, ing in enumerate(raw_ingredients):
        grams = _to_decimal(ing.get("amount_grams"))
        pct = _to_decimal(ing.get("percentage"))
        if grams is not None:
            pct = None
        role = ing.get("role") or "other"
        result.append(
            IngredientPayload(
                ingredient_id=idx,
                name=str(ing.get("ingredient_name", "")),
                percentage=pct,
                amount_grams=grams,
                is_flour=bool(ing.get("is_flour")),
                category=_ROLE_CATEGORY.get(role, IngredientCategory.OVERIG),
                allergens=(),
                allergen_free=False,
            )
        )
    return tuple(result)


def _flour_breakdown(components: tuple[ComponentResult, ...]) -> tuple[Decimal, Decimal]:
    """Totale bloem + voordeeg-bloem over alle componenten (zoals
    `integrations._compute_flour_water`, zonder de DB-water-lookup)."""
    total_flour = _D0
    prefermented = _D0
    for comp in components:
        for ir in comp.ingredients:
            if ir.is_flour:
                total_flour += ir.grams
                if comp.role == "voorbereiding":
                    prefermented += ir.grams
    return total_flour, prefermented


def _lines(node: ComponentResult, n: int) -> list[dict[str, float | None] | None]:
    """Per-regel grammen + afgeleide bakkers-% (t.o.v. de eigen bloem van dit recept),
    uitgelijnd op de `n` bron-ingredienten. None = de engine sloeg die regel over (geen
    bruikbare waarde in de gekozen modus)."""
    flour = sum((ir.grams for ir in node.ingredients if ir.is_flour), _D0)
    by_index = {ir.ingredient_id: ir for ir in node.ingredients}
    lines: list[dict[str, float | None] | None] = []
    for idx in range(n):
        ir = by_index.get(idx)
        if ir is None:
            lines.append(None)
            continue
        pct = (
            float((ir.grams / flour * _D100).quantize(_Q1, ROUND_HALF_UP)) if flour > _D0 else None
        )
        lines.append({"grams": float(ir.grams), "pct": pct})
    return lines


def _to_decimal(value: Any) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None
