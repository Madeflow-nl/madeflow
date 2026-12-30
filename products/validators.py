"""
Validators for product models.

The allergen validator is intentionally in its own file so it can be
reused by other apps (e.g. recipes Ingredient.allergens in future).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.constants import EU_ALLERGEN_CODES


def validate_allergen_codes(value: list[str]) -> None:
    """
    Validate that every item in the list is a valid EU allergen code.

    Raises ValidationError for any unrecognized code.
    """
    if not isinstance(value, list):
        raise ValidationError("Allergenen moeten een lijst zijn.")
    invalid = [code for code in value if code not in EU_ALLERGEN_CODES]
    if invalid:
        raise ValidationError(
            f"Ongeldige allergeen-codes: {', '.join(invalid)}. "
            f"Geldige codes: {', '.join(EU_ALLERGEN_CODES)}"
        )
