"""Synthetische voorbeelden voor de echte, settingsvrije receptengine."""

from __future__ import annotations

import json
import platform
from dataclasses import asdict, is_dataclass, replace
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from typing import Any

from recipes.services.calc.engine import calculate_components
from recipes.services.calc.errors import CalculationError
from recipes.services.calc.types import ComponentPayload, IngredientPayload, RecipePayload


def dec(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def ingredient(
    number: int,
    *,
    pct: str | None = None,
    grams: str | None = None,
    flour: bool = False,
    water: bool = False,
) -> IngredientPayload:
    return IngredientPayload(
        ingredient_id=number,
        name=f"ingredient-{number}",
        percentage=dec(pct),
        amount_grams=dec(grams),
        is_flour=flour,
        category="bloem" if flour else "vloeistof" if water else "overig",
        allergens=(),
        allergen_free=False,
        cost_per_kg=Decimal("2.50") if flour else None,
    )


def component(
    number: int,
    ingredients: tuple[IngredientPayload, ...] = (),
    children: tuple[ComponentPayload, ...] = (),
    *,
    pct: str | None = None,
    grams: str | None = None,
    role: str = "voorbereiding",
) -> ComponentPayload:
    return ComponentPayload(
        recipe_id=number,
        recipe_name=f"recipe-{number}",
        role=role,
        percentage=dec(pct),
        amount_grams=dec(grams),
        prep_time_hours=8,
        ingredients=ingredients,
        children=children,
    )


def wire(value: Any, key: str = "") -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    if isinstance(value, Decimal):
        value = value.copy_abs() if value.is_zero() else value
        if key == "grams":
            return format(value, ".2f")
        if key == "hydration":
            return format(value, ".1f")
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, dict):
        return {name: wire(item, name) for name, item in value.items()}
    if isinstance(value, tuple | list):
        return [wire(item) for item in value]
    return value


def examples() -> dict[str, Any]:
    i, c = ingredient, component
    base = (i(1, pct="100", flour=True), i(2, pct="50", water=True))
    starter = (i(11, pct="100", flour=True), i(12, pct="100", water=True))
    gram = (i(1, grams="300", flour=True), i(2, grams="200", water=True))
    cases: list[tuple[str, RecipePayload, tuple[int, int]]] = []

    def add(
        name: str,
        weight: str,
        ingredients: tuple[IngredientPayload, ...] = (),
        components: tuple[ComponentPayload, ...] = (),
        quantities: tuple[int, int] = (1, 7),
        losses: tuple[str, str] = ("0", "0"),
    ) -> None:
        payload = RecipePayload(
            recipe_id=100,
            recipe_name=name,
            tenant_slug="tenant-a",
            quantity=1,
            piece_weight=Decimal(weight),
            production_loss=Decimal(losses[0]),
            bake_loss=Decimal(losses[1]),
            ingredients=ingredients,
            components=components,
        )
        cases.append((name, payload, quantities))

    add(
        "pct-zero",
        "83.5",
        (
            i(1, pct="100", flour=True),
            i(2, pct="65", water=True),
            i(3, pct="2"),
            i(4, pct="0", grams="123"),
            i(5, grams="0"),
        ),
        quantities=(0, 20),
    )
    add("losses", "1000", base, losses=("10", "5"))
    add("gram", "1000", gram)
    add(
        "nested-gram",
        "1000",
        (i(1, grams="600"),),
        (c(200, (i(2, grams="250"), i(3, grams="150")), grams="400"),),
    )
    add("pct-starter", "1000", base, (c(200, starter, pct="50"),))
    add("own-gram-rest", "1000", (i(3, grams="100"),), (c(200, base, role="basisdeeg"),))
    add(
        "overweight-rest",
        "100",
        (i(3, grams="150"),),
        (c(200, base, role="basisdeeg"),),
        quantities=(1, 2),
    )
    add(
        "no-flour-rest",
        "500",
        components=(
            c(201, (i(3, grams="50"),), grams="50"),
            c(200, (i(4, grams="300"), i(5, grams="200", water=True)), role="basisdeeg"),
        ),
    )
    add(
        "live-extra",
        "1650",
        components=(c(201, (i(3, grams="100"),), pct="15"), c(200, base, role="basisdeeg")),
    )
    add(
        "nested-live",
        "2200",
        components=(
            c(201, (i(3, grams="100"),), pct="20"),
            c(200, base, (c(300, starter, pct="50"),), role="basisdeeg"),
        ),
    )
    add(
        "rounded-reference",
        "1",
        components=(
            c(201, (i(3, grams="100"),), pct="100"),
            c(
                200,
                (i(1, pct="100", flour=True), i(2, pct="65", water=True), i(4, pct="2")),
                role="basisdeeg",
            ),
        ),
    )
    add("half-cent-grams", "2.01", (i(1, grams="1", flour=True), i(2, grams="1", water=True)))
    add(
        "natural-unscaled",
        "600",
        (i(1, grams="300"),),
        (c(200, children=(c(300, (i(4, grams="200"),)),)),),
    )
    add(
        "multiple-rest",
        "1000",
        components=(c(200, base, role="basisdeeg"), c(201, base, role="basisdeeg")),
    )
    add("cycle-direct", "1000", components=(c(100, gram, grams="500"),))
    add("cycle-deep", "1000", base, (c(200, base, (c(100, starter, pct="50"),), pct="50"),))
    add("shared-sibling", "1000", base, (c(200, starter, pct="10"), c(200, starter, pct="20")))
    equal_a = c(200, base, role="basisdeeg")
    equal_b = replace(
        equal_a,
        ingredients=(
            replace(base[0], percentage=Decimal("100.00")),
            replace(base[1], percentage=Decimal("50.0")),
        ),
    )
    assert equal_a == equal_b and equal_a is not equal_b
    add(
        "equal-rest-components",
        "1650",
        components=(equal_a, equal_b, c(201, (i(3, grams="1"),), pct="15")),
        quantities=(1, 2),
    )

    output: list[dict[str, Any]] = []
    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        for name, template, quantities in cases:
            for quantity in quantities:
                payload = replace(template, quantity=quantity)
                should_fail = name.startswith("cycle-")
                expected: dict[str, Any]
                try:
                    result = calculate_components(payload)
                except CalculationError:
                    if not should_fail:
                        raise
                    expected = {"error": "CalculationError"}
                else:
                    if should_fail:
                        raise AssertionError(f"Cyclus niet geweigerd: {name}")
                    expected = {"components": wire(result)}
                output.append(
                    {"id": f"{name}-q{quantity}", "input": wire(payload), "expected": expected}
                )
    return {
        "schema": "recipe-proof-v1",
        "python": platform.python_version(),
        "precision": 28,
        "rounding": "HALF_EVEN",
        "cases": output,
    }


if __name__ == "__main__":
    print(json.dumps(examples(), separators=(",", ":"), allow_nan=False))
