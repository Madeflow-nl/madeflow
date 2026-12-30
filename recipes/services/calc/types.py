"""Calc engine types — frozen dataclasses for input and output."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

# ---------------------------------------------------------------------------
# Input types (payload)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IngredientPayload:
    """One ingredient in a recipe or component payload."""

    ingredient_id: int
    name: str
    percentage: Decimal | None
    amount_grams: Decimal | None
    is_flour: bool
    category: str  # IngredientCategory value
    allergens: tuple[str, ...]
    allergen_free: bool
    cost_per_kg: Decimal | None = None
    # Big 7 nutrition per 100g — None means unknown
    energy_kj: Decimal | None = None
    fat: Decimal | None = None
    saturated_fat: Decimal | None = None
    carbohydrates: Decimal | None = None
    sugars: Decimal | None = None
    protein: Decimal | None = None
    salt: Decimal | None = None
    # Sleutel van de regel in de database (ADR-0027), zodat de uitkomst per regel terug te
    # vinden is; None bij een payload die niet uit de database komt.
    regel_id: int | None = None
    # Weekwater (bakkersvinkje op de regel): telt mee in de grammen, niet in de hydratatie (R7b).
    is_weekwater: bool = False


@dataclass(frozen=True, slots=True)
class ComponentPayload:
    """A child recipe within a recipe payload."""

    recipe_id: int
    recipe_name: str
    role: str  # ComponentRole value
    percentage: Decimal | None
    amount_grams: Decimal | None
    prep_time_hours: int | None
    ingredients: tuple[IngredientPayload, ...]
    children: tuple[ComponentPayload, ...]
    # Rekenwijze van dit subrecept als deeg (ADR-0027): "pct", "gram" of "" (niet eenduidig,
    # de motor rekent dan zoals vóór R7a, tot de omzetting per vorm).
    rekenwijze: str = ""
    # Rekenwijze van het koppel in de ouder (ADR-0028): "pct", "gram", "rest" of "" (zoals vóór
    # R7a uit de gevulde velden, tot de omzetting per vorm).
    koppel_rekenwijze: str = ""


@dataclass(frozen=True, slots=True)
class RecipePayload:
    """Complete typed input for the calc engine."""

    recipe_id: int
    recipe_name: str
    tenant_slug: str
    quantity: int
    piece_weight: Decimal
    production_loss: Decimal  # percentage, e.g. Decimal("10") for 10%
    bake_loss: Decimal  # percentage
    ingredients: tuple[IngredientPayload, ...]
    components: tuple[ComponentPayload, ...]
    # Uitdrukkelijk doelgewicht deeg in grammen (een kuip van 50 kg is geen heel aantal broden).
    # None = het doel is aantal x stuksgewicht x verlies, zoals altijd.
    doel_deeg: Decimal | None = None
    # Rekenwijze van het recept als deeg (ADR-0027); "" = niet eenduidig (zie engine).
    rekenwijze: str = ""

    # No validation here — edge cases (quantity=0, negative) are handled
    # gracefully by the engine. Strict validation belongs at the API boundary
    # (forms/serializers in phase 2).


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IngredientResult:
    """Calculated grams for one ingredient."""

    ingredient_name: str
    ingredient_id: int
    percentage: Decimal | None
    grams: Decimal
    is_flour: bool
    cost_per_kg: Decimal | None = None
    cost: Decimal | None = None
    regel_id: int | None = None
    is_weekwater: bool = False


@dataclass(frozen=True, slots=True)
class ComponentResult:
    """Calculated component with all ingredient weights."""

    recipe_name: str
    recipe_id: int
    role: str | None
    prep_time_hours: int | None
    ingredients: tuple[IngredientResult, ...]
    hydration: Decimal | None = None
    parent_recipe_id: int | None = None
    depth: int = 0


@dataclass(frozen=True, slots=True)
class NutritionValues:
    """Big 7 nutrition values (EU 1169/2011).

    energy_kcal is derived from energy_kj (1 kcal = 4.184 kJ).
    """

    energy_kj: Decimal
    fat: Decimal
    saturated_fat: Decimal
    carbohydrates: Decimal
    sugars: Decimal
    protein: Decimal
    salt: Decimal
    is_complete: bool
    missing_ingredients: tuple[str, ...]
    energy_kcal: Decimal = field(init=False)

    def __post_init__(self) -> None:
        derived = (self.energy_kj / Decimal("4.184")).quantize(
            Decimal("0.1"),
            rounding=ROUND_HALF_UP,
        )
        object.__setattr__(self, "energy_kcal", derived)


@dataclass(frozen=True, slots=True)
class AllergenEntry:
    """Single allergen with EU code, label, and source ingredients."""

    code: str
    label: str
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AllergenReport:
    """Aggregated allergen data for a recipe."""

    allergens: tuple[AllergenEntry, ...]
    missing: tuple[str, ...]  # ingredients without allergen data


@dataclass(frozen=True, slots=True)
class IngredientDeclaration:
    """EU 1169/2011 ingredient declaration."""

    html: str  # formatted HTML with <strong> for allergens
    parts: tuple[str, ...]  # individual ingredient names, heaviest first


@dataclass(frozen=True, slots=True)
class CostReport:
    """Cost breakdown for a recipe calculation."""

    total_cost: Decimal
    cost_per_piece: Decimal | None
    missing_ingredients: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CalculationResult:
    """Complete calculation result — immutable, built once with all integrations."""

    recipe_name: str
    tenant_slug: str
    quantity: int
    piece_weight: Decimal
    production_loss: Decimal
    bake_loss: Decimal
    total_dough_weight: Decimal
    total_flour_weight: Decimal
    expected_yield: Decimal
    expected_yield_per_piece: Decimal
    components: tuple[ComponentResult, ...]
    hydration: Decimal | None
    percent_prefermented_flour: Decimal | None
    allergens: AllergenReport
    nutrition_per_100g: NutritionValues
    nutrition_per_piece: NutritionValues | None
    ingredient_declaration: IngredientDeclaration
    cost: CostReport | None
