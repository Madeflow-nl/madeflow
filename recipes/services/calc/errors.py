"""Calc engine errors."""

from __future__ import annotations


class CalculationError(ValueError):
    """Recipe cannot be calculated.

    Extends ValueError for backwards compatibility with existing exception
    handlers that catch ValueError for circular references etc.

    Examples: circular reference, insufficient data, impossible constraints.
    """


class RecipeValidationError(ValueError):
    """Payload data is invalid.

    Examples: negative quantity, missing required fields, inconsistent tree.
    """
