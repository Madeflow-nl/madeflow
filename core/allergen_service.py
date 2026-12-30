"""
Allergen hint-check service.

Compares ingredient text against selected allergens and returns
advisory warnings. Never blocks saving - hints only.

This is a pure function with no database access, making it
easily testable and reusable across modules.

Future: add optional `recipe_allergens` parameter for integration
with the recipes module (see PLAN_RECEPTUREN).
"""

from __future__ import annotations

import re
from typing import NamedTuple

from core.constants import EU_ALLERGEN_CODES, EU_ALLERGEN_HINTS, EU_ALLERGEN_LABELS

_KORT_ZOEKWOORD = 3


class AllergenHint(NamedTuple):
    """A single allergen hint/warning."""

    code: str
    label: str
    direction: str  # "missing" or "extra"
    hint: str


def check_allergen_hints(
    ingredients_text: str,
    selected_allergens: list[str],
) -> list[AllergenHint]:
    """
    Compare ingredient text with selected allergens.

    Returns a list of hints:
    - direction="missing": ingredient text contains a search term
      but the corresponding allergen is not selected.
    - direction="extra": allergen is selected but no search term
      found in ingredient text (soft hint).

    Args:
        ingredients_text: Free-text ingredient list (Dutch).
        selected_allergens: List of allergen codes the baker selected.

    Returns:
        List of AllergenHint items. Empty list = no issues found.
    """
    if not ingredients_text.strip():
        return []

    hints: list[AllergenHint] = []
    text_lower = ingredients_text.lower()

    # Check each allergen for matches in the text
    for code, terms in EU_ALLERGEN_HINTS.items():
        label = EU_ALLERGEN_LABELS[code]
        has_match = _text_contains_any_term(text_lower, terms)
        is_selected = code in selected_allergens

        if has_match and not is_selected:
            # Found in text but not selected - likely forgotten
            matched_term = _first_matching_term(text_lower, terms)
            hints.append(
                AllergenHint(
                    code=code,
                    label=label,
                    direction="missing",
                    hint=f"Ingrediënten bevatten '{matched_term}' maar {label} is niet aangevinkt.",
                )
            )
        elif is_selected and not has_match:
            # Selected but not found in text - maybe intentional
            hints.append(
                AllergenHint(
                    code=code,
                    label=label,
                    direction="extra",
                    hint=f"{label} is aangevinkt maar niet herkend in de ingrediënten.",
                )
            )

    return hints


def suggest_allergens_for_name(name: str) -> list[dict[str, str]]:
    """
    Suggest allergens based on an ingredient name.

    Checks the name against EU allergen search terms and returns
    a list of suggested allergens with the matched term.

    Args:
        name: Ingredient name, e.g. "Tarwebloem", "Boter".

    Returns:
        List of dicts with keys: code, label, matched_term.
        Empty list if no matches found.
    """
    name_lower = name.lower()
    suggestions: list[dict[str, str]] = []

    for code, terms in EU_ALLERGEN_HINTS.items():
        if _text_contains_any_term(name_lower, terms):
            suggestions.append(
                {
                    "code": code,
                    "label": EU_ALLERGEN_LABELS[code],
                    "matched_term": _first_matching_term(name_lower, terms),
                }
            )

    return suggestions


# ============================================================
# Allergen normalisation (free NL/EN terms -> EU codes)
# ============================================================
#
# Single source of truth for mapping free-text allergen terms to valid
# EU codes. Used by the fix_allergen_codes command (COMMIT_2) and the
# Product.save() safety net (COMMIT_3) so every write path shares one
# mapping. The Form/Serializer keep validate_allergen_codes as the loud
# front door; this is the fail-closed fallback for callers that bypass it.

# Auto-derived term -> code map from the hint table (NL search terms).
# Covers tarwe/rogge/haver/spelt -> gluten, melk -> milk, ei -> eggs,
# soja -> soy, sesam -> sesame, etc. Built once at import time.
_HINT_TO_CODE: dict[str, str] = {
    term: code for code, terms in EU_ALLERGEN_HINTS.items() for term in terms
}

# Small explicit table for terms that are NOT in the hints (EN variants
# and the bare word "noten"). Keep this minimal - do not duplicate terms
# that already resolve via _HINT_TO_CODE.
_EXTRA_TERM_TO_CODE: dict[str, str] = {
    "wheat": "gluten",
    "rye": "gluten",
    "emmertarwe": "gluten",
    "soybeans": "soy",
    "noten": "nuts",
}

# Legacy NL subtype-labels with the variant between parentheses, e.g.
# "gluten (tarwe)". These collapse to the root code because
# EU_ALLERGEN_CODES has no separate subtype allergen. Ported 1:1 from the
# old recipes fix_allergen_codes command so ingredient behaviour is
# unchanged after it moved onto this shared helper.
_SUBTYPE_LABEL_TO_CODE: dict[str, str] = {
    "gluten (tarwe)": "gluten",
    "gluten (haver)": "gluten",
    "gluten (rogge)": "gluten",
    "gluten (spelt)": "gluten",
    "gluten (gerst)": "gluten",
    "gluten (kamut)": "gluten",
    "noten (amandel)": "nuts",
    "noten (walnoot)": "nuts",
    "noten (hazelnoot)": "nuts",
    "noten (cashew)": "nuts",
    "noten (pecan)": "nuts",
    "noten (paranoot)": "nuts",
    "noten (pistache)": "nuts",
    "noten (macadamia)": "nuts",
}


def normalize_allergens(codes: list[str], drop_unknown: bool = False) -> list[str]:
    """Map free NL/EN allergen terms to valid EU codes.

    Resolution per term (exact-match, case-sensitive, conform existing code):
    1. Already a valid EU code -> kept.
    2. Found in the hint table -> mapped to its code.
    3. Found in the small extra table -> mapped to its code.
    4. Found in the legacy subtype-label table -> mapped to its root code.
    5. Otherwise unknown -> dropped if drop_unknown=True, else kept.

    Args:
        codes: Raw allergen terms/codes (free NL/EN input).
        drop_unknown: When True, unresolved terms are dropped (used by
            products/import so an invalid code never blocks a save). When
            False (default, ingredient behaviour) they are kept so the
            caller can log them as unmapped.

    Returns:
        Sorted, de-duplicated list of resolved codes.
    """
    result: set[str] = set()
    for raw in codes:
        if raw in EU_ALLERGEN_CODES:
            result.add(raw)
        elif raw in _HINT_TO_CODE:
            result.add(_HINT_TO_CODE[raw])
        elif raw in _EXTRA_TERM_TO_CODE:
            result.add(_EXTRA_TERM_TO_CODE[raw])
        elif raw in _SUBTYPE_LABEL_TO_CODE:
            result.add(_SUBTYPE_LABEL_TO_CODE[raw])
        elif not drop_unknown:
            result.add(raw)
        # else: unknown + drop_unknown -> dropped
    return sorted(result)


def _term_komt_voor(text: str, term: str) -> bool:
    """Een kort zoekwoord ("ei") telt alleen als heel woord: "eigen tekst" bevat geen eieren.

    Langere woorden blijven ook binnen een samenstelling gelden ("tarwebloem").
    """
    if len(term) > _KORT_ZOEKWOORD:
        return term in text
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text) is not None


def _text_contains_any_term(text: str, terms: tuple[str, ...]) -> bool:
    """Check if text contains any of the search terms."""
    return any(_term_komt_voor(text, term) for term in terms)


def _first_matching_term(text: str, terms: tuple[str, ...]) -> str:
    """Return the first term that matches in the text."""
    for term in terms:
        if _term_komt_voor(text, term):
            return term
    return ""
