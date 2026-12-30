"""Resultschema van de parse-stap: dataclasses + de structured-output JSON Schema.

De dataclasses zijn de interne vorm waarmee de rest van de pijplijn werkt; het
`RESULT_JSON_SCHEMA` is de vorm die we via `output_config.format` aan Claude
opleggen zodat de respons gegarandeerd valide JSON is. JSON Schema dwingt geen
numerieke constraints af (geen `> 0`); die validatie doet de parse-service in een
eigen laag (COMMIT_5b).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CONFIDENCE_LEVELS = ("hoog", "midden", "onzeker")

# Rol per ingredient - rijker dan een is_flour-bool, nodig om bloem van vloeistof/
# voordeeg/inclusie te onderscheiden (bakkers-% + latere hydratatie-regel). `flour`
# stuurt is_flour; de overige rollen tellen niet als bloem.
INGREDIENT_ROLES = ("flour", "liquid", "salt", "leaven", "inclusion", "fat", "other")

# Bloem-basis-conventie per recept (de "100% waarvan"): telt de 100% de EIGEN bloem
# (main_flour, voordeeg erop) of de TOTALE bloem incl. voordeeg (total_flour, gesplitst)?
# unknown = niet te bepalen (bv. %-only dat niet optelt). DETECTEREN, niet toepassen.
FLOUR_BASIS = ("main_flour", "total_flour", "unknown")

# Recept-type: ambachtelijk deeg (bakkers-%) vs cake/consument (stuks/volume) vs other.
RECIPE_TYPES = ("dough", "cake", "other")


class ParseError(Exception):
    """De parse-stap kon niet fail-closed worden uitgevoerd (geen key, ongeldige respons)."""


@dataclass
class ParsedIngredient:
    """Een ingredientregel met bron + zekerheid; percentage OF amount_grams gevuld."""

    ingredient_name: str
    percentage: float | None
    amount_grams: float | None
    unit: str | None
    is_flour: bool
    role: str
    source_text: str
    confidence: str


@dataclass
class ComponentLink:
    """Verwijzing van een hoofdrecept naar een voordeeg (child) met een rol."""

    child_name: str
    role: str


@dataclass
class SanityChecks:
    """Uitkomst van de automatische controles per recept."""

    flour_sum_pct: float | None
    flour_sum_ok: bool
    notes: str


@dataclass
class ParsedRecipe:
    """Een geparst recept of voordeeg (voordegen dragen role='voorbereiding')."""

    name: str
    total_pct: float | None
    confidence: str
    source_cells: str | None
    ingredients: list[ParsedIngredient]
    components: list[ComponentLink] = field(default_factory=list)
    preparation_steps: list[str] = field(default_factory=list)
    sanity: SanityChecks | None = None
    role: str | None = None
    # Conventie-detectie (COMMIT_4): gedetecteerd, nog niet toegepast.
    flour_basis: str | None = None  # main_flour | total_flour | unknown
    recipe_type: str | None = None  # dough | cake | other
    convention_note: str | None = None  # bron-citaat van de conventie
    # Losse tips/opmerkingen van de bakker (COMMIT_5): de ziel, niet wegsaneren.
    notes: str = ""
    # Opbrengst uit de bron (batch-opbrengst COMMIT_6): de prompt vroeg dit al,
    # nu is er een plek. Additief met default None: oude opgeslagen parses
    # blijven laden. yield_grams is deterministisch omgerekend (units.py),
    # nooit door het model zelf.
    yield_count: float | None = None  # opbrengst in stuks ("42 stuks")
    yield_grams: float | None = None  # deeggewicht/opbrengst-gewicht in gram
    yield_source_text: str | None = None  # letterlijke bronregel


@dataclass
class ParseResult:
    """Het volledige parse-resultaat: hoofdrecepten + voordegen."""

    recipes: list[ParsedRecipe]
    components: list[ParsedRecipe]


def _nullable(type_name: str) -> dict[str, Any]:
    """JSON Schema voor een nullable veld (anyOf is expliciet ondersteund)."""
    return {"anyOf": [{"type": type_name}, {"type": "null"}]}


_INGREDIENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "ingredient_name": {"type": "string"},
        "percentage": _nullable("number"),
        "amount_grams": _nullable("number"),
        "unit": _nullable("string"),
        "is_flour": {"type": "boolean"},
        "role": {"type": "string", "enum": list(INGREDIENT_ROLES)},
        "source_text": {"type": "string"},
        "confidence": {"type": "string", "enum": list(CONFIDENCE_LEVELS)},
    },
    "required": [
        "ingredient_name",
        "percentage",
        "amount_grams",
        "unit",
        "is_flour",
        "role",
        "source_text",
        "confidence",
    ],
}

_COMPONENT_LINK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"child_name": {"type": "string"}, "role": {"type": "string"}},
    "required": ["child_name", "role"],
}

_SANITY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "flour_sum_pct": _nullable("number"),
        "flour_sum_ok": {"type": "boolean"},
        "notes": {"type": "string"},
    },
    "required": ["flour_sum_pct", "flour_sum_ok", "notes"],
}


def _recipe_schema(*, with_role: bool) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "name": {"type": "string"},
        "total_pct": _nullable("number"),
        "confidence": {"type": "string", "enum": list(CONFIDENCE_LEVELS)},
        "source_cells": _nullable("string"),
        "ingredients": {"type": "array", "items": _INGREDIENT_SCHEMA},
        "components": {"type": "array", "items": _COMPONENT_LINK_SCHEMA},
        "preparation_steps": {"type": "array", "items": {"type": "string"}},
        "sanity": _SANITY_SCHEMA,
        "flour_basis": {"type": "string", "enum": list(FLOUR_BASIS)},
        "recipe_type": {"type": "string", "enum": list(RECIPE_TYPES)},
        "convention_note": _nullable("string"),
        "notes": {"type": "string"},
        # Opbrengst (COMMIT_6): stuks en/of rauw gewicht + eenheid; het systeem
        # rekent om (units.py), het model niet.
        "yield_count": _nullable("number"),
        "yield_amount": _nullable("number"),
        "yield_unit": _nullable("string"),
        "yield_source_text": _nullable("string"),
    }
    required = list(properties.keys())
    if with_role:
        properties["role"] = {"type": "string"}
        required.append("role")
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


RESULT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "recipes": {"type": "array", "items": _recipe_schema(with_role=False)},
        "components": {"type": "array", "items": _recipe_schema(with_role=True)},
    },
    "required": ["recipes", "components"],
}
