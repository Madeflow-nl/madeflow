"""Gedeelde test-factories voor de recepten-import-review-tests.

Bouwt de `raw_parse`-vormen (ingredient-regels, recept-knopen, gededupte childs)
die de review-tests delen. Geen `test`-prefix in de bestandsnaam, dus de Django
test-runner verzamelt deze module niet als test-module; ze wordt enkel geimporteerd.
"""

from __future__ import annotations

from typing import Any


def _ingredient(name: str, pct: float, *, is_flour: bool = False) -> dict[str, Any]:
    return {
        "ingredient_name": name,
        "percentage": pct,
        "amount_grams": None,
        "unit": None,
        "is_flour": is_flour,
        "source_text": f"{name} {pct}",
        "confidence": "hoog",
    }


def _raw_parse() -> dict[str, Any]:
    return {
        "recipes": [
            {
                "name": "Testbrood",
                "total_pct": None,
                "confidence": "hoog",
                "source_cells": None,
                "ingredients": [
                    _ingredient("Bloem A", 60, is_flour=True),
                    _ingredient("Bloem B", 30, is_flour=True),
                    _ingredient("Water", 50),
                ],
                "components": [],
                "preparation_steps": [],
                "sanity": None,
                "role": None,
            }
        ],
        "components": [],
        "children": [],
        "classifications": {"Testbrood": "recept"},
        "flags": [
            {"kind": "flour_sum", "message": "bloem 90%", "subject": "Testbrood"},
            {"kind": "near_match", "message": "lijkt op iets", "subject": "Speltdesem"},
        ],
    }


def _recipe_node(name: str, ingredients: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": name,
        "total_pct": None,
        "confidence": "hoog",
        "source_cells": None,
        "ingredients": ingredients,
        "components": [],
        "preparation_steps": [],
        "sanity": None,
        "role": None,
    }


def _liquid(name: str, grams: float, *, is_soak: bool = False) -> dict[str, Any]:
    return {
        "ingredient_name": name,
        "percentage": None,
        "amount_grams": grams,
        "unit": "g",
        "is_flour": False,
        "role": "liquid",
        "is_soak": is_soak,
        "source_text": f"{name} {grams}",
        "confidence": "hoog",
    }


def _flour(name: str, grams: float) -> dict[str, Any]:
    return {
        "ingredient_name": name,
        "percentage": None,
        "amount_grams": grams,
        "unit": "g",
        "is_flour": True,
        "role": "flour",
        "source_text": f"{name} {grams}",
        "confidence": "hoog",
    }


def _deduped_child(name: str, *, defined: bool, link_count: int = 1) -> dict[str, Any]:
    return {
        "canonical_name": name,
        "normalized": name.strip().lower().replace(" ", ""),
        "variants": [name],
        "link_count": link_count,
        "referencing": [],
        "defined": defined,
    }
