"""Calc engine integrations — orchestrate engine + allergens + nutrition + declaration + cost."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from core.constants import EU_ALLERGEN_LABELS
from core.logging import get_logger
from recipes.services.calc.engine import calculate_components, doelgewicht
from recipes.services.calc.types import (
    AllergenEntry,
    AllergenReport,
    CalculationResult,
    ComponentPayload,
    ComponentResult,
    CostReport,
    IngredientDeclaration,
    IngredientPayload,
    NutritionValues,
    RecipePayload,
)
from recipes.services.calc.verlies import opbrengst, verliesfactor

logger = get_logger(__name__)

_D0 = Decimal("0")
_D100 = Decimal("100")
_D1000 = Decimal("1000")
_Q001 = Decimal("0.001")
_Q01 = Decimal("0.01")
_Q1 = Decimal("0.1")

_NUTRITION_FIELDS = (
    "energy_kj",
    "fat",
    "saturated_fat",
    "carbohydrates",
    "sugars",
    "protein",
    "salt",
)

_NUTRITION_ROUNDING: dict[str, Decimal] = {
    "energy_kj": Decimal("1"),
    "fat": _Q1,
    "saturated_fat": _Q01,
    "carbohydrates": _Q1,
    "sugars": _Q1,
    "protein": _Q1,
    "salt": _Q01,
}


def compute_full_result(payload: RecipePayload) -> CalculationResult:
    """Orchestrate: engine -> allergens -> nutrition -> declaration -> cost."""
    _detect_gram_only_in_pct(payload)
    components = calculate_components(payload)
    ingredient_lookup = _collect_ingredient_payloads(payload)

    # Metrics
    loss_factor = verliesfactor(payload.production_loss, payload.bake_loss)
    target = doelgewicht(payload)
    # Met een doelgewicht is het aantal stuks geen heel getal (50 kg is 54,35 broden); wat per
    # stuk wordt uitgedrukt deelt door dat echte aantal.
    stuks = Decimal(payload.quantity)
    if payload.doel_deeg is not None and payload.piece_weight > _D0 and loss_factor > _D0:
        stuks = target / (payload.piece_weight * loss_factor)
    total_flour, total_water, voorbereiding_flour = _compute_flour_water(
        components, ingredient_lookup
    )

    hydration: Decimal | None = None
    if total_flour > _D0:
        hydration = (total_water / total_flour * _D100).quantize(_Q1, rounding=ROUND_HALF_UP)

    ppf: Decimal | None = None
    if voorbereiding_flour > _D0 and total_flour > _D0:
        ppf = (voorbereiding_flour / total_flour * _D100).quantize(_Q1, rounding=ROUND_HALF_UP)

    tdw = target.quantize(_Q01, rounding=ROUND_HALF_UP)
    # Opbrengst = doel / verliesfactor (R7b), zodat per stuk bij een bestelling precies het
    # stuksgewicht terugkomt. Een verlies van 100 % of meer weigert al bij ``verliesfactor``
    # hierboven (ValueError: het recept is niet door te rekenen); de invoer laat het niet toe.
    exp_yield = opbrengst(target, payload.production_loss, payload.bake_loss).quantize(
        _Q01, rounding=ROUND_HALF_UP
    )
    exp_yield_pp = (exp_yield / stuks).quantize(_Q01, rounding=ROUND_HALF_UP) if stuks > 0 else _D0

    allergens = _aggregate_allergens(payload)
    nutrition_100g, nutrition_piece = _compute_nutrition(
        components, ingredient_lookup, tdw, payload.piece_weight
    )
    declaration = _generate_declaration(components, ingredient_lookup)
    cost = _compute_cost(components, stuks)

    return CalculationResult(
        recipe_name=payload.recipe_name,
        tenant_slug=payload.tenant_slug,
        quantity=payload.quantity,
        piece_weight=payload.piece_weight,
        production_loss=payload.production_loss,
        bake_loss=payload.bake_loss,
        total_dough_weight=tdw,
        total_flour_weight=total_flour.quantize(_Q01, rounding=ROUND_HALF_UP),
        expected_yield=exp_yield,
        expected_yield_per_piece=exp_yield_pp,
        components=components,
        hydration=hydration,
        percent_prefermented_flour=ppf,
        allergens=allergens,
        nutrition_per_100g=nutrition_100g,
        nutrition_per_piece=nutrition_piece,
        ingredient_declaration=declaration,
        cost=cost,
    )


# ---------------------------------------------------------------------------
# Observability vangnet (C3) — detecteer + log, geen herrekening
# ---------------------------------------------------------------------------


def _detect_gram_only_in_pct(payload: RecipePayload) -> None:
    """Log een gram-only-onderdeel/ingredient dat in pct-modus terechtkomt.

    Read-only vangnet: na C1 (save-laag) + C2 (backfill) zou dit zeldzaam moeten
    zijn (bloem-loos recept dat niet afleidbaar was, of onverwachte data). De
    engine telt zo'n onderdeel rauw mee (`_resolve_target`) of slaat een
    ingredient stil over (`_calc_ingredients`); dit maakt die staat niet-stil.
    HERREKENT NIET en raakt geen rekenpad - alleen een gestructureerde warning.

    De modus-bepaling spiegelt `engine._calc_node` (basisdeeg-rest valt buiten
    `others`, `total_pct > 0` = pct-modus). Houd die twee in sync.
    """

    def _walk(
        recipe_id: int,
        recipe_name: str,
        ingredients: tuple[IngredientPayload, ...],
        components: tuple[ComponentPayload, ...],
    ) -> None:
        # Spiegelt engine._calc_node: basisdeeg-rest (rol basisdeeg, geen pct én
        # geen grammen) staat buiten de modus-bepaling.
        others = [
            c
            for c in components
            if not (c.role == "basisdeeg" and c.percentage is None and c.amount_grams is None)
        ]
        total_pct = sum((i.percentage or _D0) for i in ingredients) + sum(
            (c.percentage or _D0) for c in others
        )

        if total_pct > _D0:
            gram_only_ingredients = [
                i.name for i in ingredients if i.percentage is None and i.amount_grams is not None
            ]
            gram_only_components = [
                c.recipe_name for c in others if c.percentage is None and c.amount_grams is not None
            ]
            if gram_only_ingredients or gram_only_components:
                logger.warning(
                    "recipe_calc_gram_only_in_pct",
                    root_recipe_id=payload.recipe_id,
                    node_recipe_id=recipe_id,
                    node_recipe_name=recipe_name,
                    gram_only_ingredients=gram_only_ingredients or None,
                    gram_only_components=gram_only_components or None,
                )

        for comp in components:
            _walk(comp.recipe_id, comp.recipe_name, comp.ingredients, comp.children)

    _walk(payload.recipe_id, payload.recipe_name, payload.ingredients, payload.components)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _collect_ingredient_payloads(
    payload: RecipePayload,
) -> dict[int, IngredientPayload]:
    """Build ingredient_id -> IngredientPayload lookup from the full tree."""
    result: dict[int, IngredientPayload] = {}

    def _walk(
        ingredients: tuple[IngredientPayload, ...],
        components: tuple[ComponentPayload, ...],
    ) -> None:
        for ing in ingredients:
            result[ing.ingredient_id] = ing
        for comp in components:
            _walk(comp.ingredients, comp.children)

    _walk(payload.ingredients, payload.components)
    return result


def _compute_flour_water(
    components: tuple[ComponentResult, ...],
    ingredient_lookup: dict[int, IngredientPayload],
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (total_flour, werkend water, voorbereiding_flour) over de hele boom.

    Werkend water = alle vloeistof behalve de regels met het weekwatervinkje (R7b); weekwater
    telt mee in de grammen van het deeg, niet in de hydratatie. Water uit subrecepten telt mee.
    """
    total_flour = _D0
    total_water = _D0
    voorbereiding_flour = _D0

    for comp in components:
        for ir in comp.ingredients:
            if ir.is_flour:
                total_flour += ir.grams
                if comp.role == "voorbereiding":
                    voorbereiding_flour += ir.grams
            ip = ingredient_lookup.get(ir.ingredient_id)
            if ip and ip.category == "vloeistof" and not ir.is_weekwater:
                total_water += ir.grams

    return total_flour, total_water, voorbereiding_flour


# ---------------------------------------------------------------------------
# Allergens
# ---------------------------------------------------------------------------


# parity met het andere pad bewaakt door recipes/tests/test_allergen_parity.py - wijzig je dit, draai die test
def _aggregate_allergens(payload: RecipePayload) -> AllergenReport:
    """Collect allergens from the full payload tree (no DB access)."""
    allergen_map: dict[str, set[str]] = {}
    missing: list[str] = []

    def _walk(
        ingredients: tuple[IngredientPayload, ...],
        components: tuple[ComponentPayload, ...],
    ) -> None:
        for ing in ingredients:
            if ing.allergens:
                for code in ing.allergens:
                    allergen_map.setdefault(code, set()).add(ing.name)
            elif not ing.allergen_free:
                missing.append(ing.name)
        for comp in components:
            _walk(comp.ingredients, comp.children)

    _walk(payload.ingredients, payload.components)

    allergens = tuple(
        AllergenEntry(
            code=code,
            label=EU_ALLERGEN_LABELS.get(code, code),
            sources=tuple(sorted(sources)),
        )
        for code, sources in sorted(allergen_map.items())
    )

    seen: set[str] = set()
    unique_missing: list[str] = []
    for name in missing:
        if name not in seen:
            seen.add(name)
            unique_missing.append(name)

    return AllergenReport(allergens=allergens, missing=tuple(unique_missing))


# ---------------------------------------------------------------------------
# Nutrition
# ---------------------------------------------------------------------------


def _compute_nutrition(
    components: tuple[ComponentResult, ...],
    ingredient_lookup: dict[int, IngredientPayload],
    total_dough_weight: Decimal,
    piece_weight: Decimal,
) -> tuple[NutritionValues, NutritionValues | None]:
    """Compute per-100g and per-piece nutrition from component results."""
    totals: dict[str, Decimal] = dict.fromkeys(_NUTRITION_FIELDS, _D0)
    missing: list[str] = []
    has_any = False

    for comp in components:
        for ir in comp.ingredients:
            ip = ingredient_lookup.get(ir.ingredient_id)
            if ip is None or any(getattr(ip, f) is None for f in _NUTRITION_FIELDS):
                missing.append(ir.ingredient_name)
                continue
            has_any = True
            for f in _NUTRITION_FIELDS:
                val = getattr(ip, f)
                totals[f] += val * ir.grams / _D100

    missing_sorted = tuple(sorted(set(missing)))
    is_complete = len(missing_sorted) == 0

    if not has_any or total_dough_weight <= _D0:
        return _zero_nutrition(missing_sorted), None

    # Per 100g
    raw_100g = {f: totals[f] / total_dough_weight * _D100 for f in _NUTRITION_FIELDS}
    rounded_100g = {
        f: raw_100g[f].quantize(_NUTRITION_ROUNDING[f], rounding=ROUND_HALF_UP)
        for f in _NUTRITION_FIELDS
    }
    nv_100g = NutritionValues(
        **rounded_100g, is_complete=is_complete, missing_ingredients=missing_sorted
    )

    # Per piece
    nv_piece: NutritionValues | None = None
    if piece_weight > _D0:
        raw_piece = {f: totals[f] / total_dough_weight * piece_weight for f in _NUTRITION_FIELDS}
        rounded_piece = {
            f: raw_piece[f].quantize(_NUTRITION_ROUNDING[f], rounding=ROUND_HALF_UP)
            for f in _NUTRITION_FIELDS
        }
        nv_piece = NutritionValues(
            **rounded_piece, is_complete=is_complete, missing_ingredients=missing_sorted
        )

    return nv_100g, nv_piece


def _zero_nutrition(missing: tuple[str, ...]) -> NutritionValues:
    """Return all-zero NutritionValues with is_complete=False."""
    return NutritionValues(
        energy_kj=_D0,
        fat=_D0,
        saturated_fat=_D0,
        carbohydrates=_D0,
        sugars=_D0,
        protein=_D0,
        salt=_D0,
        is_complete=False,
        missing_ingredients=missing,
    )


# ---------------------------------------------------------------------------
# Declaration
# ---------------------------------------------------------------------------


# parity met het andere pad bewaakt door recipes/tests/test_declaration_parity.py - wijzig je dit, draai die test
def _generate_declaration(
    components: tuple[ComponentResult, ...],
    ingredient_lookup: dict[int, IngredientPayload],
) -> IngredientDeclaration:
    """Generate EU 1169/2011 ingredient declaration sorted by weight."""
    # Sum grams per ingredient name across all components
    totals: dict[str, Decimal] = {}
    for comp in components:
        for ir in comp.ingredients:
            totals[ir.ingredient_name] = totals.get(ir.ingredient_name, _D0) + ir.grams

    if not totals:
        return IngredientDeclaration(html="", parts=())

    # Names that carry allergens
    allergen_names: set[str] = set()
    for ip in ingredient_lookup.values():
        if ip.allergens:
            allergen_names.add(ip.name)

    # Sort by weight descending, alphabetical tiebreaker for equal weights
    sorted_items = sorted(totals.items(), key=lambda x: (-x[1], x[0]))

    parts: list[str] = []
    html_parts: list[str] = []
    for name, _weight in sorted_items:
        if name in allergen_names:
            parts.append(name.upper())
            html_parts.append(f"<strong>{name.upper()}</strong>")
        else:
            parts.append(name.lower())
            html_parts.append(name.lower())

    return IngredientDeclaration(html=", ".join(html_parts), parts=tuple(parts))


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


def _compute_cost(
    components: tuple[ComponentResult, ...],
    quantity: Decimal,
) -> CostReport | None:
    """Compute cost from ingredient cost_per_kg. None if no cost data."""
    total = _D0
    missing: list[str] = []
    has_any = False

    for comp in components:
        for ir in comp.ingredients:
            if ir.cost_per_kg is not None:
                total += ir.cost_per_kg * ir.grams / _D1000
                has_any = True
            else:
                missing.append(ir.ingredient_name)

    if not has_any:
        return None

    cost_per_piece: Decimal | None = None
    if quantity > 0:
        cost_per_piece = (total / quantity).quantize(_Q01, rounding=ROUND_HALF_UP)

    return CostReport(
        total_cost=total.quantize(_Q01, rounding=ROUND_HALF_UP),
        cost_per_piece=cost_per_piece,
        missing_ingredients=tuple(sorted(set(missing))),
    )
