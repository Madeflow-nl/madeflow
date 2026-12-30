"""
Recipe calculation service.

Calculates ingredient weights for both simple and composed recipes.
All calculations use Decimal for precision.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from core.logging import get_logger
from recipes.services.calc import types as calc_types

# Backward compatibility re-exports - imported by production app and tests
from recipes.services.recipe_allergens import (
    aggregate_recipe_allergens as aggregate_recipe_allergens,
)
from recipes.services.recipe_allergens import (
    get_all_nested_compositions as get_all_nested_compositions,
)
from recipes.services.recipe_declarations import (
    generate_ingredient_declaration as generate_ingredient_declaration,
)
from recipes.services.recipe_declarations import (
    generate_ingredient_declaration_from_percentages as generate_ingredient_declaration_from_percentages,
)

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.calc.stand import Bron

logger = get_logger(__name__)


@dataclass
class NutritionalValues:
    """Big 7 nutrition values with EU 1169/2011 rounding rules.

    Rounding is applied at output time only — intermediate calculations
    use full Decimal precision.
    """

    energy_kj: Decimal  # 0 decimals
    energy_kcal: Decimal  # 1 decimal (derived: kJ / 4.184)
    fat: Decimal  # 1 decimal
    saturated_fat: Decimal  # 2 decimals
    carbohydrates: Decimal  # 1 decimal
    sugars: Decimal  # 1 decimal
    protein: Decimal  # 1 decimal
    salt: Decimal  # 2 decimals
    is_complete: bool  # False if any ingredient is missing data
    missing_ingredients: list[str]  # names of ingredients without values


@dataclass
class NestedRecipeInfo:
    """Info about a nested sub-recipe for flat card display."""

    recipe_id: int
    recipe_name: str
    depth: int  # 0 = direct child, 1 = grandchild, etc.
    via: str | None  # Name of the intermediate recipe
    parent_recipe_id: int | None
    prep_time_hours: int | None
    ingredients: list[dict[str, Any]]  # [{name, amount_grams, percentage, is_flour, ...}]
    scale_factor: Decimal  # Altijd 1; geschaalde grammen komen uit bereken (ADR-0028)
    composition_percentage: float | None = None  # Percentage on the RecipeComposition


@dataclass
class IngredientResult:
    """Result for a single ingredient calculation."""

    ingredient_name: str
    ingredient_id: int
    percentage: Decimal | None
    grams: Decimal
    is_flour: bool
    cost_per_kg: Decimal | None = None
    cost: Decimal | None = None
    regel_id: int | None = None
    is_weekwater: bool = False


@dataclass
class ComponentResult:
    """Result for a recipe component (or the single recipe itself)."""

    recipe_name: str
    recipe_id: int
    role: str | None  # 'voorbereiding' | 'hoofddeeg' | 'afwerking' | 'enkel' | None (parent)
    prep_time_hours: int | None
    ingredients: list[IngredientResult]
    hydration: Decimal | None = None
    parent_recipe_id: int | None = None  # None = direct child of the root recipe
    depth: int = 0  # 0 = direct child, 1 = grandchild, etc.


@dataclass
class CalculationResult:
    """Complete calculation result for a recipe."""

    recipe_name: str
    quantity: int
    piece_weight: Decimal
    production_loss: Decimal
    bake_loss: Decimal
    total_dough_weight: Decimal
    total_flour_weight: Decimal
    expected_yield: Decimal
    expected_yield_per_piece: Decimal
    components: list[ComponentResult]
    totals_per_ingredient: dict[str, Decimal] = field(default_factory=dict)
    total_cost: Decimal | None = None
    cost_per_piece: Decimal | None = None
    missing_cost_ingredients: list[str] = field(default_factory=list)
    total_formula: list[dict[str, Any]] = field(default_factory=list)
    percent_prefermented_flour: Decimal | None = None
    total_water_weight: Decimal = field(default_factory=lambda: Decimal("0"))
    total_hydration: Decimal | None = None
    nutrition_per_100g: NutritionalValues | None = None
    nutrition_per_piece: NutritionalValues | None = None


def decimaal(tekst: str) -> str:
    """Een getal met punt in het decimaalteken van de actieve taal: nl "162,2", en "162.2" (proef
    Ruben 9 dec, F5: het werkvel schreef een punt waar het scherm een komma toont)."""
    from django.utils.formats import get_format

    return tekst.replace(".", str(get_format("DECIMAL_SEPARATOR")))


def format_weight(grams: Decimal) -> str:
    """Format weight for display, met het decimaalteken van de actieve taal.

    >= 10000g: "xx,x kg" (1 decimal)
    >= 1000g: "x,xx kg" (2 decimals)
    < 1000g: "xxx g" (whole number, rounded)
    """
    if grams >= Decimal("10000"):
        kg = grams / Decimal("1000")
        return decimaal(f"{kg:.1f}") + " kg"
    elif grams >= Decimal("1000"):
        kg = grams / Decimal("1000")
        return decimaal(f"{kg:.2f}") + " kg"
    elif Decimal("0") < grams < Decimal("1"):
        return decimaal(f"{grams:.1f}") + " g"
    else:
        rounded = int(grams.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        return f"{rounded} g"


_NUTRITION_FIELDS = (
    "energy_kj",
    "fat",
    "saturated_fat",
    "carbohydrates",
    "sugars",
    "protein",
    "salt",
)


def resolve_recipe_loss(recipe: Recipe) -> tuple[Decimal, Decimal]:
    """Effectief productie- en bakverlies voor een recept (single source).

    Cascade per veld: recept-override -> tenant-default -> 0. Een recept zonder
    eigen instelling volgt zo de bakkerij-standaard i.p.v. stil op 0% te vallen.
    Fail-safe: een recept zonder tenant (edge) valt terug op 0 zonder crash.

    Returns:
        (production_loss, bake_loss) als percentages (Decimal).
    """
    if recipe.production_loss is not None:
        prod_loss = recipe.production_loss
    elif hasattr(recipe, "tenant"):
        prod_loss = recipe.tenant.default_production_loss
    else:
        prod_loss = Decimal("0")

    if recipe.bake_loss is not None:
        bake = recipe.bake_loss
    elif hasattr(recipe, "tenant"):
        bake = recipe.tenant.default_bake_loss
    else:
        bake = Decimal("0")

    return prod_loss, bake


def _to_legacy_result(
    new: calc_types.CalculationResult,
    payload: calc_types.RecipePayload,
) -> CalculationResult:
    """Convert new calc engine CalculationResult to legacy CalculationResult.

    Used by calculate().
    """
    from recipes.services.calc.integrations import _collect_ingredient_payloads

    components: list[ComponentResult] = []
    totals_per_ingredient: dict[str, Decimal] = {}

    for nc in new.components:
        ings: list[IngredientResult] = []
        for ni in nc.ingredients:
            ings.append(
                IngredientResult(
                    ingredient_name=ni.ingredient_name,
                    ingredient_id=ni.ingredient_id,
                    percentage=ni.percentage,
                    grams=ni.grams,
                    is_flour=ni.is_flour,
                    cost_per_kg=ni.cost_per_kg,
                    cost=ni.cost,
                    regel_id=ni.regel_id,
                    is_weekwater=ni.is_weekwater,
                )
            )
            totals_per_ingredient[ni.ingredient_name] = (
                totals_per_ingredient.get(ni.ingredient_name, Decimal("0")) + ni.grams
            )
        components.append(
            ComponentResult(
                recipe_name=nc.recipe_name,
                recipe_id=nc.recipe_id,
                role=nc.role,
                prep_time_hours=nc.prep_time_hours,
                ingredients=ings,
                hydration=nc.hydration,
                parent_recipe_id=nc.parent_recipe_id,
                depth=nc.depth,
            )
        )

    # Total formula (baker's percentages relative to total flour)
    total_formula: list[dict[str, Any]] = []
    if new.total_flour_weight > 0:
        for name, grams in sorted(totals_per_ingredient.items(), key=lambda x: x[1], reverse=True):
            total_formula.append(
                {
                    "name": name,
                    "grams": grams,
                    "percentage": (grams / new.total_flour_weight * Decimal("100")).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    ),
                }
            )

    # Total water weight (from payload ingredient categories)
    ing_lookup = _collect_ingredient_payloads(payload)
    total_water = sum(
        (
            ni.grams
            for nc in new.components
            for ni in nc.ingredients
            if ing_lookup.get(ni.ingredient_id)
            and ing_lookup[ni.ingredient_id].category == "vloeistof"
        ),
        Decimal("0"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    calc_result = CalculationResult(
        recipe_name=new.recipe_name,
        quantity=new.quantity,
        # Weergave op 2 decimalen: de motor rekent per batch met het exacte stuk (batch / verlies /
        # aantal, ``bereken._stuk_van_de_batch``); het scherm toont het op 0,01 g.
        piece_weight=new.piece_weight.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        production_loss=new.production_loss,
        bake_loss=new.bake_loss,
        total_dough_weight=new.total_dough_weight,
        total_flour_weight=new.total_flour_weight,
        expected_yield=new.expected_yield,
        expected_yield_per_piece=new.expected_yield_per_piece,
        components=components,
        totals_per_ingredient=totals_per_ingredient,
        total_cost=new.cost.total_cost if new.cost else None,
        cost_per_piece=new.cost.cost_per_piece if new.cost else None,
        missing_cost_ingredients=(list(new.cost.missing_ingredients) if new.cost else []),
        total_formula=total_formula,
        percent_prefermented_flour=new.percent_prefermented_flour,
        total_water_weight=total_water,
        total_hydration=new.hydration,
    )

    # Nutrition (convert new NutritionValues to legacy NutritionalValues)
    nv = new.nutrition_per_100g
    if any(getattr(nv, f) > 0 for f in _NUTRITION_FIELDS):
        calc_result.nutrition_per_100g = _to_legacy_nutrition(nv)
    if new.nutrition_per_piece:
        nvp = new.nutrition_per_piece
        if any(getattr(nvp, f) > 0 for f in _NUTRITION_FIELDS):
            calc_result.nutrition_per_piece = _to_legacy_nutrition(nvp)

    return calc_result


def _to_legacy_nutrition(nv: calc_types.NutritionValues) -> NutritionalValues:
    """Convert new NutritionValues to legacy NutritionalValues."""
    return NutritionalValues(
        energy_kj=nv.energy_kj,
        energy_kcal=nv.energy_kcal,
        fat=nv.fat,
        saturated_fat=nv.saturated_fat,
        carbohydrates=nv.carbohydrates,
        sugars=nv.sugars,
        protein=nv.protein,
        salt=nv.salt,
        is_complete=nv.is_complete,
        missing_ingredients=list(nv.missing_ingredients),
    )


def calculate(
    recipe: Recipe,
    quantity: int,
    stuksgewicht: Decimal,
    production_loss: Decimal = Decimal("0"),
    bake_loss: Decimal = Decimal("0"),
    doel_deeg: Decimal | None = None,
    standen: Bron | None = None,
) -> CalculationResult:
    """Recipe calculator - thin wrapper around new calc engine (de facade binnen ``calc/``,
    ADR-0007). Aanroepers buiten de rekenkern vragen ``bereken`` (ADR-0028).

    *stuksgewicht*: het gewicht per stuk dat de aanroeper kiest (``bereken``: het productgewicht
    of de batch gedeeld door het aantal), nooit het stuksgewicht van het recept (R16f).

    Builds a RecipePayload from DB, runs compute_full_result(), and
    converts the result back to legacy types for backwards compatibility.
    ``standen`` (R14b): per recept eerst de stand in het geheugen (``calc/stand.py``).
    """
    from recipes.services.calc.integrations import compute_full_result
    from recipes.services.calc.payload_io import build_payload_from_recipe

    payload = build_payload_from_recipe(
        recipe,
        quantity,
        stuksgewicht,
        production_loss,
        bake_loss,
        doel_deeg=doel_deeg,
        standen=standen,
    )
    new = compute_full_result(payload)
    return _to_legacy_result(new, payload)


def nested_compositions_for_display(
    recipe: Recipe, standen: Any = None, nested: list[NestedRecipeInfo] | None = None
) -> list[NestedRecipeInfo]:
    """Geneste sub-recepten met grammen GESCHAALD volgens de reken-engine.

    De engine is leidend (één bron van waarheid). In plaats van de rauwe
    opgeslagen compositie-grammen, die de recept-schaling negeren, levert deze
    functie per geneste component de door de engine berekende, geschaalde
    grammen. Daardoor is "verbruikt" op de detailpagina gelijk aan "gemaakt" op
    elke diepte: de reconciliatie-invariant uit
    ``recipes/tests/test_calc_nested_regression.py``.

    Fail-safe: zonder batch of bij een calc-fout valt de functie terug
    op de rauwe structuur (nooit NaN/negatief, nooit een lege boom).

    ``standen`` en ``nested`` (R14e): een versie in het geheugen; de boom komt dan van de
    aanroeper (``versie_lezen``) en de grammen van ``bereken`` op de standen.
    """
    if nested is None:
        nested = get_all_nested_compositions(recipe.id)
    if not nested:
        return nested

    from recipes.services.calc.bereken import stuks_van_de_batch

    try:
        result = stuks_van_de_batch(recipe, 1, standen)
    except ValueError:
        return nested

    # Engine-grammen per (parent, component) en per regel: de canonieke waarde. Per regel en
    # niet per ingrediënt, want één ingrediënt kan twee regels zijn (water en weekwater).
    engine_grams: dict[tuple[int | None, int], dict[int, Decimal]] = {}
    for comp in result.components:
        regels = engine_grams.setdefault((comp.parent_recipe_id, comp.recipe_id), {})
        for ing in comp.ingredients:
            if ing.regel_id is not None:
                regels[ing.regel_id] = ing.grams

    scaled: list[NestedRecipeInfo] = []
    for info in nested:
        berekend = engine_grams.get((info.parent_recipe_id, info.recipe_id))
        if berekend is None:
            # De motor rekende dit onderdeel niet (dieper dan de motor gaat): rauw tonen.
            scaled.append(info)
            continue
        # Een regel die de motor overslaat (procentregel zonder percentage) weegt productie
        # niet af; de opgeslagen grammen daarvan zijn verouderd en tonen we niet.
        new_ingredients: list[dict[str, Any]] = [
            {**raw, "amount_grams": float(berekend.get(raw["regel_id"], Decimal("0")))}
            for raw in info.ingredients
        ]
        scaled.append(replace(info, ingredients=new_ingredients))

    return scaled
