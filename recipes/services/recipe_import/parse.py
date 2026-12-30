"""Parse-service: genormaliseerde invoer -> gestructureerde recepten via Claude.

Orkestreert de bevroren prompt + de mockbare client (`client.py`) en valideert
het resultaat in een **eigen laag** (numeriek > 0, verplichte velden) omdat JSON
Schema dat niet afdwingt. Tenant-agnostisch; geen DB-schrijf, geen request.tenant.
De echte Claude-call draait pas op de feature/prod-server (key in env); tests
injecteren een fake client.
"""

from __future__ import annotations

from typing import Any

from recipes.services.recipe_import.client import RecipeParseClient, default_client
from recipes.services.recipe_import.ingest import NormalizedInput
from recipes.services.recipe_import.schema import (
    CONFIDENCE_LEVELS,
    FLOUR_BASIS,
    INGREDIENT_ROLES,
    RECIPE_TYPES,
    ComponentLink,
    ParsedIngredient,
    ParsedRecipe,
    ParseError,
    ParseResult,
    SanityChecks,
)
from recipes.services.recipe_import.units import to_grams


def parse(normalized: NormalizedInput, *, client: RecipeParseClient | None = None) -> ParseResult:
    """Stuur de genormaliseerde invoer naar Claude en lever een gevalideerd ParseResult."""
    client = client or default_client()
    raw = client.extract(_build_content(normalized))
    return _build_result(raw)


def _build_content(normalized: NormalizedInput) -> list[dict[str, Any]]:
    """Bouw de user-content: platte tekst (excel) of een content-block (foto/pdf)."""
    payload = normalized.payload
    if isinstance(payload, str):
        return [{"type": "text", "text": payload}]
    return [payload, {"type": "text", "text": "Extraheer alle recepten uit dit bestand."}]


def _build_result(raw: dict[str, Any]) -> ParseResult:
    try:
        recipes = [_build_recipe(r) for r in raw["recipes"]]
        components = [_build_recipe(r) for r in raw["components"]]
    except (KeyError, TypeError) as exc:
        raise ParseError(f"Onverwachte parse-vorm: {type(exc).__name__}") from exc
    return ParseResult(recipes=recipes, components=components)


def _build_recipe(raw: dict[str, Any]) -> ParsedRecipe:
    links = [
        ComponentLink(child_name=c["child_name"], role=c["role"]) for c in raw.get("components", [])
    ]
    return ParsedRecipe(
        name=raw["name"],
        total_pct=raw.get("total_pct"),
        confidence=_require_confidence(raw.get("confidence")),
        source_cells=raw.get("source_cells"),
        ingredients=[_build_ingredient(i) for i in raw["ingredients"]],
        components=links,
        preparation_steps=list(raw.get("preparation_steps", [])),
        sanity=_build_sanity(raw.get("sanity")),
        role=raw.get("role"),
        # Gedetecteerde conventie (COMMIT_4): alleen vastleggen, niet toepassen.
        flour_basis=_one_of(raw.get("flour_basis"), FLOUR_BASIS),
        recipe_type=_one_of(raw.get("recipe_type"), RECIPE_TYPES),
        convention_note=raw.get("convention_note"),
        # Notities/tips van de bakker (COMMIT_5): bewaren, niet wegsaneren.
        notes=str(raw.get("notes") or ""),
        # Opbrengst (COMMIT_6): fail-safe naar None bij onzin (0, negatief,
        # niet-numeriek) - het veld blijft dan leeg en de import gedraagt zich
        # exact als voorheen; de review-stap (COMMIT_7) laat de bakker altijd
        # expliciet bevestigen, dus onzeker prefillen is geen risico.
        yield_count=_positive_or_none(raw.get("yield_count")),
        yield_grams=_yield_grams(raw),
        yield_source_text=raw.get("yield_source_text") or None,
    )


def _positive_or_none(value: Any) -> float | None:
    """Fail-safe: alleen een echt getal > 0 telt, al het andere wordt None."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return float(value)


def _yield_grams(raw: dict[str, Any]) -> float | None:
    """Opbrengst-gewicht deterministisch naar gram (zelfde route als ingredienten)."""
    amount = _positive_or_none(raw.get("yield_amount"))
    if amount is None:
        return None
    conv = to_grams(amount, raw.get("yield_unit"))
    return float(conv.grams) if conv.grams is not None else None


def _one_of(value: Any, allowed: tuple[str, ...]) -> str | None:
    """Geef de waarde terug als ze in de toegestane set zit, anders None (fail-safe)."""
    return value if isinstance(value, str) and value in allowed else None


def _build_ingredient(raw: dict[str, Any]) -> ParsedIngredient:
    name = raw.get("ingredient_name")
    source_text = raw.get("source_text")
    if not name or not source_text:
        raise ParseError("Ingredient mist ingredient_name of source_text.")
    percentage = raw.get("percentage")
    _require_positive(percentage, "percentage", name)
    unit = raw.get("unit")
    confidence = _require_confidence(raw.get("confidence"))

    # De hoeveelheid (rauwe waarde in 'unit') deterministisch naar grammen via
    # units.py - niet door het model laten omrekenen. Ruwe/onbekende eenheden
    # leveren geen grammen + onzeker (units.py is fail-closed, crasht nooit).
    amount_grams: float | None = None
    raw_amount = raw.get("amount_grams")
    if raw_amount is not None:
        conv = to_grams(raw_amount, unit)
        amount_grams = float(conv.grams) if conv.grams is not None else None
        if conv.onzeker:
            confidence = "onzeker"

    # Niet-meetbaar (geen % en geen bruikbare grammen, bv. "een snufje"): behoud
    # het ingredient + markeer onzeker i.p.v. de hele import te laten falen.
    if percentage is None and amount_grams is None:
        confidence = "onzeker"

    # De rol stuurt is_flour (single source of truth); role-loze/oudere input valt
    # terug op de is_flour-bool.
    role = _resolve_role(raw.get("role"), bool(raw.get("is_flour", False)))

    return ParsedIngredient(
        ingredient_name=name,
        percentage=percentage,
        amount_grams=amount_grams,
        unit=unit,
        is_flour=role == "flour",
        role=role,
        source_text=source_text,
        confidence=confidence,
    )


def _resolve_role(raw_role: Any, raw_is_flour: bool) -> str:
    """Valideer de ingredient-rol; bij ontbreken afleiden uit is_flour (backward-compat)."""
    if isinstance(raw_role, str) and raw_role in INGREDIENT_ROLES:
        return raw_role
    return "flour" if raw_is_flour else "other"


def _build_sanity(raw: Any) -> SanityChecks | None:
    if not isinstance(raw, dict):
        return None
    return SanityChecks(
        flour_sum_pct=raw.get("flour_sum_pct"),
        flour_sum_ok=bool(raw.get("flour_sum_ok", False)),
        notes=str(raw.get("notes", "")),
    )


def _require_positive(value: Any, field_name: str, ingredient: str) -> None:
    """Eigen-laag-validatie: een getal moet > 0 zijn (JSON Schema dwingt dat niet af)."""
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ParseError(f"Ongeldige {field_name} voor '{ingredient}': {value!r} (moet > 0).")


def _require_confidence(value: Any) -> str:
    if value not in CONFIDENCE_LEVELS:
        raise ParseError(f"Ongeldige confidence: {value!r}.")
    return str(value)
