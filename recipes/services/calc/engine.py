"""Calc engine — pure gram calculation from RecipePayload to ComponentResult tuple.

One recursive function (_calc_node) dispatches to three mode-specific
helpers:
- _calc_pct: baker's percentage (flour universe)
- _calc_gram_proportional: scale all amounts to reach target
- _calc_gram_basisdeeg: known amounts direct, basisdeeg gets rest weight

De motor raadt niet (COMMIT_R7a, ADR-0028): een deeg rekent volgens zijn rekenwijze ("pct",
"gram") en een koppel volgens de rekenwijze van het koppel ("pct", "gram", "rest"). Alleen een
deeg zonder rekenwijze (niet eenduidig, ook niet via ``rekenwijze.bepaal`` in ``payload_io``) en
een koppel zonder rekenwijze rekenen nog zoals vóór R7a: de functies met ``geraden`` in de naam,
tot de omzetting per vorm (COMMIT_R7c).

No DB access, no Django imports.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from recipes.services.calc.errors import CalculationError
from recipes.services.calc.types import (
    ComponentPayload,
    ComponentResult,
    IngredientPayload,
    IngredientResult,
    RecipePayload,
)
from recipes.services.calc.verlies import verliesfactor

_D0 = Decimal("0")
_D100 = Decimal("100")
_Q01 = Decimal("0.01")
_Q1 = Decimal("0.1")

# (ingredient results, flour grams, water grams)
_IngCalc = tuple[tuple[IngredientResult, ...], Decimal, Decimal]


def doelgewicht(payload: RecipePayload) -> Decimal:
    """Het doel in grammen deeg waar de motor naartoe rekent.

    Met ``doel_deeg`` is dat het doel (het receptscherm met een batchgewicht). Zonder is het
    aantal x stuksgewicht x verlies; productie, bereiding en massabalans rekenen altijd zo.
    """
    if payload.doel_deeg is not None:
        return payload.doel_deeg
    loss_factor = verliesfactor(payload.production_loss, payload.bake_loss)
    return Decimal(payload.quantity) * payload.piece_weight * loss_factor


def calculate_components(payload: RecipePayload) -> tuple[ComponentResult, ...]:
    """Calculate ingredient grams for all components in a recipe.

    Pure function: no DB access, no side effects.
    Returns flat tuple of ComponentResult for every calculated node.
    """
    target = doelgewicht(payload)

    return _calc_node(
        recipe_id=payload.recipe_id,
        recipe_name=payload.recipe_name,
        ingredients=payload.ingredients,
        components=payload.components,
        target=target,
        role=None,
        prep_time_hours=None,
        parent_recipe_id=None,
        depth=0,
        visited=frozenset(),
        rekenwijze=payload.rekenwijze,
    )


_REKENWIJZEN_DEEG = ("", "pct", "gram")
_REKENWIJZEN_KOPPEL = ("", "pct", "gram", "rest")


def _is_rest(comp: ComponentPayload) -> bool:
    """Een basisdeeg dat de rest van het gewicht krijgt.

    Volgens de rekenwijze van het koppel; zonder rekenwijze (tot de omzetting per vorm) een
    basisdeeg zonder percentage en zonder gewicht, zoals vóór R7a.
    """
    if comp.koppel_rekenwijze:
        return comp.koppel_rekenwijze == "rest"
    return comp.role == "basisdeeg" and comp.percentage is None and comp.amount_grams is None


def _controleer_rekenwijzen(
    recipe_name: str, rekenwijze: str, components: tuple[ComponentPayload, ...]
) -> None:
    """Een onbekende rekenwijze is een fout, geen stille terugval."""
    if rekenwijze not in _REKENWIJZEN_DEEG:
        raise CalculationError(f"Onbekende rekenwijze '{rekenwijze}' in '{recipe_name}'")
    for comp in components:
        if comp.koppel_rekenwijze not in _REKENWIJZEN_KOPPEL:
            raise CalculationError(
                f"Onbekende rekenwijze '{comp.koppel_rekenwijze}' van het koppel "
                f"'{comp.recipe_name}' in '{recipe_name}'"
            )


def _reken_strikt(
    rekenwijze: str,
    ingredients: tuple[IngredientPayload, ...],
    others: tuple[ComponentPayload, ...],
    basisdeeg_rest: tuple[ComponentPayload, ...],
    target: Decimal,
    visited: frozenset[int],
) -> _ModeResult:
    """De eigen regels volgens de rekenwijze van het deeg (ADR-0028: de motor raadt niet).

    "pct": procentmodus, ook als er grammen naast de percentages staan; een basisdeeg als rest
    leent zijn gewicht per gram hoofddeegmeel (of per gram deeg als het geen meel heeft,
    V-variant-zm). "gram": naar verhouding van de gewichten, ook als er percentages naast staan.
    """
    if rekenwijze == "gram":
        if basisdeeg_rest:
            raise CalculationError("Een basisdeeg als rest hoort in een procentdeeg")
        if any(i.amount_grams is None for i in ingredients):
            raise CalculationError("Een regel zonder gewicht in een gramdeeg")
        return _calc_gram_proportional(ingredients, others, target)
    total_pct = _som_pct(ingredients, others)
    if basisdeeg_rest and target > _D0:
        for comp in basisdeeg_rest:
            ratio = _basisdeeg_ratio(comp, target, visited)
            if ratio is not None:
                total_pct += ratio * _D100
    if total_pct <= _D0:
        raise CalculationError("Een procentdeeg zonder percentages")
    return _calc_pct(ingredients, target, total_pct)


def _reken_geraden(
    ingredients: tuple[IngredientPayload, ...],
    others: tuple[ComponentPayload, ...],
    basisdeeg_rest: tuple[ComponentPayload, ...],
    target: Decimal,
    visited: frozenset[int],
) -> _ModeResult:
    """Een deeg zonder rekenwijze (niet eenduidig): de modus zoals vóór R7a uit de gevulde velden,
    tot de omzetting per vorm (COMMIT_R7c). ``recept_rekenweg meet`` telt deze degen.

    "Leen de basisdeeg-bloem": een wrapper zonder eigen gramregels deelt de bloem van zijn
    rest-basisdeeg als basis, zodat extra's als % van die bloem meeschalen.
    """
    total_pct = _som_pct(ingredients, others)
    bd_ratios = _borrow_basisdeeg_ratios(basisdeeg_rest, ingredients, target, visited)
    if bd_ratios:
        total_pct += sum((r * _D100 for r in bd_ratios.values()), _D0)
    if total_pct > _D0:
        return _calc_pct(ingredients, target, total_pct)
    if basisdeeg_rest:
        return _calc_gram_basisdeeg(ingredients)
    return _calc_gram_proportional(ingredients, others, target)


def _som_pct(
    ingredients: tuple[IngredientPayload, ...], others: tuple[ComponentPayload, ...]
) -> Decimal:
    return sum((i.percentage or _D0 for i in ingredients), _D0) + sum(
        (c.percentage or _D0 for c in others), _D0
    )


def _calc_node(
    *,
    recipe_id: int,
    recipe_name: str,
    ingredients: tuple[IngredientPayload, ...],
    components: tuple[ComponentPayload, ...],
    target: Decimal,
    role: str | None,
    prep_time_hours: int | None,
    parent_recipe_id: int | None,
    depth: int,
    visited: frozenset[int],
    rekenwijze: str = "",
) -> tuple[ComponentResult, ...]:
    """Reken het deeg volgens zijn rekenwijze en daal af in de koppels.

    ``rekenwijze`` leeg = niet eenduidig: de modus van vóór R7a (``_reken_geraden``).
    """
    if recipe_id in visited:
        raise CalculationError(f"Circular reference: recipe '{recipe_name}' (id={recipe_id})")
    visited = visited | {recipe_id}
    _controleer_rekenwijzen(recipe_name, rekenwijze, components)

    basisdeeg_rest = tuple(c for c in components if _is_rest(c))
    others = tuple(c for c in components if c not in basisdeeg_rest)

    if rekenwijze:
        ing_results, flour_sum, water_sum, flour_weight, scale = _reken_strikt(
            rekenwijze, ingredients, others, basisdeeg_rest, target, visited
        )
    else:
        ing_results, flour_sum, water_sum, flour_weight, scale = _reken_geraden(
            ingredients, others, basisdeeg_rest, target, visited
        )

    # Build this node's result
    hydration: Decimal | None = None
    if flour_sum > _D0:
        hydration = (water_sum / flour_sum * _D100).quantize(_Q1, rounding=ROUND_HALF_UP)

    this_result = ComponentResult(
        recipe_name=recipe_name,
        recipe_id=recipe_id,
        role=role,
        prep_time_hours=prep_time_hours,
        ingredients=ing_results,
        hydration=hydration,
        parent_recipe_id=parent_recipe_id,
        depth=depth,
    )

    all_results: list[ComponentResult] = [this_result]
    known_total = sum((r.grams for r in ing_results), _D0)

    # Sub-components (excluding rest-weight basisdeeg)
    for comp in others:
        child_target = _resolve_target(comp, flour_weight, scale)
        if child_target is None:
            continue
        known_total += child_target
        all_results.extend(
            _calc_node(
                recipe_id=comp.recipe_id,
                recipe_name=comp.recipe_name,
                ingredients=comp.ingredients,
                components=comp.children,
                target=child_target,
                role=comp.role,
                prep_time_hours=comp.prep_time_hours,
                parent_recipe_id=recipe_id,
                depth=depth + 1,
                visited=visited,
                rekenwijze=comp.rekenwijze,
            )
        )

    all_results.extend(
        _calc_basisdeeg_rest(basisdeeg_rest, target, known_total, recipe_id, depth, visited)
    )
    return tuple(all_results)


def _calc_basisdeeg_rest(
    basisdeeg_rest: tuple[ComponentPayload, ...],
    target: Decimal,
    known_total: Decimal,
    parent_recipe_id: int,
    depth: int,
    visited: frozenset[int],
) -> list[ComponentResult]:
    """Basisdeeg = rest-gewicht (target - known). Bij 'borrow' is `total_pct` al met de live
    basisdeeg-ratio opgehoogd, dus `flour_weight` en de extra's (% van die bloem) kloppen en
    schalen; de basisdeeg neemt nog steeds de rest, wat de afronding absorbeert (exact totaal)
    en numeriek gelijk is aan ratio x bloem. Bij een te zwaar bekend deel: lege component."""
    out: list[ComponentResult] = []
    for comp in basisdeeg_rest:
        basisdeeg_target = target - known_total
        if basisdeeg_target <= _D0:
            out.append(
                ComponentResult(
                    recipe_name=comp.recipe_name,
                    recipe_id=comp.recipe_id,
                    role=comp.role,
                    prep_time_hours=comp.prep_time_hours,
                    ingredients=(),
                    parent_recipe_id=parent_recipe_id,
                    depth=depth + 1,
                )
            )
            continue
        out.extend(
            _calc_node(
                recipe_id=comp.recipe_id,
                recipe_name=comp.recipe_name,
                ingredients=comp.ingredients,
                components=comp.children,
                target=basisdeeg_target,
                role=comp.role,
                prep_time_hours=comp.prep_time_hours,
                parent_recipe_id=parent_recipe_id,
                depth=depth + 1,
                visited=visited,
                rekenwijze=comp.rekenwijze,
            )
        )
        known_total += basisdeeg_target
    return out


# ---------------------------------------------------------------------------
# Mode-specific ingredient calculations
# ---------------------------------------------------------------------------

# Return type for mode helpers: (ing_results, flour_sum, water_sum, flour_weight, scale)
_ModeResult = tuple[tuple[IngredientResult, ...], Decimal, Decimal, Decimal | None, Decimal | None]


def _calc_pct(
    ingredients: tuple[IngredientPayload, ...],
    target: Decimal,
    total_pct: Decimal,
) -> _ModeResult:
    """Baker's percentage: flour_weight = target / (total_pct/100)."""
    flour_weight = target / (total_pct / _D100)
    ing_results, flour_sum, water_sum = _calc_ingredients(ingredients, flour_weight=flour_weight)
    return ing_results, flour_sum, water_sum, flour_weight, None


def _calc_gram_basisdeeg(
    ingredients: tuple[IngredientPayload, ...],
) -> _ModeResult:
    """Gram + basisdeeg: own amounts used as-is (pre-scaled by payload_io)."""
    ing_results, flour_sum, water_sum = _calc_ingredients(ingredients)
    return ing_results, flour_sum, water_sum, None, None


def _calc_gram_proportional(
    ingredients: tuple[IngredientPayload, ...],
    others: tuple[ComponentPayload, ...],
    target: Decimal,
) -> _ModeResult:
    """Gram proportional: scale all amounts by target / total_grams."""
    total_grams = sum((i.amount_grams or _D0) for i in ingredients) + sum(
        (c.amount_grams or _D0) for c in others
    )
    if total_grams <= _D0:
        return (), _D0, _D0, None, None
    scale = target / total_grams
    ing_results, flour_sum, water_sum = _calc_ingredients(ingredients, scale=scale)
    return ing_results, flour_sum, water_sum, None, scale


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _natural_total(comp: ComponentPayload) -> Decimal:
    """Het eigen natuurlijke totaalgewicht van een kind: som directe
    ingredient-grammen + recursief de natuurlijke totalen van zijn children.

    Puur-pct ingrediënten (amount_grams=None) tellen als 0 — een kind zonder
    enig gram-anker geeft 0 terug. Geen DB, payload-lokaal.
    """
    own = sum((i.amount_grams or _D0 for i in comp.ingredients), _D0)
    nested = sum((_natural_total(c) for c in comp.children), _D0)
    return own + nested


def _resolve_target(
    comp: ComponentPayload,
    flour_weight: Decimal | None,
    scale: Decimal | None,
) -> Decimal | None:
    """Het doelgewicht van een koppel volgens de rekenwijze van het koppel.

    "pct": % x meel van de ouder; "gram": gram x schaal (in een procentdeeg het gewicht zelf).
    Een koppel zonder het getal van zijn rekenwijze is een fout, geen stil natuurlijk gewicht.
    Zonder rekenwijze: ``_resolve_target_geraden`` (tot de omzetting per vorm).
    """
    if comp.koppel_rekenwijze == "pct":
        if flour_weight is None or comp.percentage is None:
            raise CalculationError(
                f"Koppel '{comp.recipe_name}' rekent in procenten zonder percentage of meel"
            )
        return (comp.percentage / _D100 * flour_weight).quantize(_Q01, rounding=ROUND_HALF_UP)
    if comp.koppel_rekenwijze == "gram":
        if comp.amount_grams is None:
            raise CalculationError(f"Koppel '{comp.recipe_name}' rekent in gram zonder gewicht")
        if scale is not None:
            return (comp.amount_grams * scale).quantize(_Q01, rounding=ROUND_HALF_UP)
        return comp.amount_grams
    return _resolve_target_geraden(comp, flour_weight, scale)


def _resolve_target_geraden(
    comp: ComponentPayload,
    flour_weight: Decimal | None,
    scale: Decimal | None,
) -> Decimal | None:
    """Een koppel zonder rekenwijze: het doel uit de gevulde velden zoals vóór R7a, tot de
    omzetting per vorm (COMMIT_R7c). ``recept_rekenweg meet`` telt het vangnet hieronder."""
    if flour_weight is not None and comp.percentage is not None:
        return (comp.percentage / _D100 * flour_weight).quantize(_Q01, rounding=ROUND_HALF_UP)
    if comp.amount_grams is not None:
        if scale is not None:
            return (comp.amount_grams * scale).quantize(_Q01, rounding=ROUND_HALF_UP)
        return comp.amount_grams
    # Vangnet: een component zonder pct én zonder amount_grams zou anders (met
    # zijn hele geneste tak) onzichtbaar verdwijnen. Val terug op het eigen
    # natuurlijke totaalgewicht van het kind, ongeschaald. Een puur-pct kind zonder
    # gram-anker geeft 0 -> None (bewuste fail-closed grens: geen gewicht verzinnen).
    if comp.percentage is None:
        natural = _natural_total(comp)
        if natural > _D0:
            return natural
    return None


def _basisdeeg_ratio(
    comp: ComponentPayload, target: Decimal, visited: frozenset[int]
) -> Decimal | None:
    """Het live gewicht-per-HOOFDDEEG-bloem van een basisdeeg-component (intrinsiek,
    schaal-invariant).

    Reken het basisdeeg één keer door op een referentie-`target`; de verhouding
    totaalgewicht / bloemgewicht is onafhankelijk van die target. De noemer is bewust de
    **hoofddeeg-bloem** (de eigen, top-level bloem van het basisdeeg), NIET de totale bloem
    incl. voordeeg/desem: zo blijven extra's (% van die bloem) stabiel als een sub-recept
    later anders gemodelleerd wordt (bv. een desem-grandchild gesplitst in meel+water).
    Zo kan de wrapper die bloem lenen als gedeelde basis waarop extra's als % schalen.
    Heeft het basisdeeg geen eigen bloem, dan is de noemer het hele basisdeeg (regel
    V-variant-zm, COMMIT_R7a): de extra's gelden dan als % van het basisdeeg. `None` alleen
    als het basisdeeg niets weegt (caller valt terug op rest-gewicht).
    """
    ref = _calc_node(
        recipe_id=comp.recipe_id,
        recipe_name=comp.recipe_name,
        ingredients=comp.ingredients,
        components=comp.children,
        target=target,
        role=comp.role,
        prep_time_hours=comp.prep_time_hours,
        parent_recipe_id=None,
        depth=0,
        visited=visited,
        rekenwijze=comp.rekenwijze,
    )
    total = sum((ir.grams for cr in ref for ir in cr.ingredients), _D0)
    # Hoofddeeg-bloem = de eigen bloem van de top-level node (ref[0]), niet de geneste
    # voordeeg/desem-bloem. Stabiel onder her-modellering van een sub-recept.
    main_flour = sum((ir.grams for ir in ref[0].ingredients if ir.is_flour), _D0)
    noemer = main_flour if main_flour > _D0 else total
    return (total / noemer) if noemer > _D0 else None


def _borrow_basisdeeg_ratios(
    basisdeeg_rest: tuple[ComponentPayload, ...],
    ingredients: tuple[IngredientPayload, ...],
    target: Decimal,
    visited: frozenset[int],
) -> dict[int, Decimal] | None:
    """De live bloem-ratio per rest-gewicht-basisdeeg, of None als de wrapper de bloem
    NIET mag lenen (rest-gewicht-fallback).

    Lenen mag alleen als de wrapper geen eigen GRAM-ingredienten heeft (die horen niet in
    de pct-modus thuis en zouden wegvallen - decision 2), `target` positief is, en elk
    basisdeeg bloem heeft (decision 3). Eigen PERCENTAGE-ingredienten mogen wel: die rekenen
    als % van de geleende bloem (Bloembrood: 6,69% bloemen/kruiden op Zondagsbrood kreeg
    anders het hele deeg, 25 nov 2026). Bij twijfel: None -> caller houdt rest-gewicht.
    Alleen voor een deeg zonder rekenwijze (``_reken_geraden``).
    """
    if not basisdeeg_rest or target <= _D0:
        return None
    if any(ing.percentage is None for ing in ingredients):
        return None
    ratios: dict[int, Decimal] = {}
    for comp in basisdeeg_rest:
        ratio = _basisdeeg_ratio(comp, target, visited)
        if ratio is None:
            return None
        ratios[id(comp)] = ratio
    return ratios


def _calc_ingredients(
    ingredients: tuple[IngredientPayload, ...],
    *,
    flour_weight: Decimal | None = None,
    scale: Decimal | None = None,
) -> _IngCalc:
    """Calculate ingredient grams in one of three modes.

    flour_weight given: pct mode (grams = pct/100 x flour_weight)
    scale given:        proportional gram mode (grams = amount x scale)
    neither:            direct gram mode (grams = amount as-is)
    """
    results: list[IngredientResult] = []
    flour_sum = _D0
    water_sum = _D0

    for ing in ingredients:
        if flour_weight is not None:
            if ing.percentage is None:
                # Alleen een getypt gewicht in een procentdeeg: dat gewicht, zoals een koppel op
                # vast gewicht (bakkersregel 1, 6 dec 2026). Eerder viel de regel weg, ook in productie.
                if ing.amount_grams is None:
                    continue
                grams = ing.amount_grams.quantize(_Q01, rounding=ROUND_HALF_UP)
            else:
                grams = (ing.percentage / _D100 * flour_weight).quantize(
                    _Q01, rounding=ROUND_HALF_UP
                )
        elif scale is not None:
            if ing.amount_grams is None:
                continue
            grams = (ing.amount_grams * scale).quantize(_Q01, rounding=ROUND_HALF_UP)
        else:
            if ing.amount_grams is None:
                continue
            grams = ing.amount_grams.quantize(_Q01, rounding=ROUND_HALF_UP)

        results.append(
            IngredientResult(
                ingredient_name=ing.name,
                ingredient_id=ing.ingredient_id,
                percentage=ing.percentage,
                grams=grams,
                is_flour=ing.is_flour,
                cost_per_kg=ing.cost_per_kg,
                regel_id=ing.regel_id,
                is_weekwater=ing.is_weekwater,
            )
        )

        if ing.is_flour:
            flour_sum += grams
        if ing.category == "vloeistof":
            water_sum += grams

    return tuple(results), flour_sum, water_sum
