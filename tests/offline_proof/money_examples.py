"""Synthetische geldreferenties uit echte, settingsvrije modules."""

from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from typing import Any

from kassa.services.kastelling_bedragen import coupures_naar_euro
from pricing.utils import (
    derived_price,
    incl_to_excl,
    price_excl_to_incl,
    quantize_for_display,
)
from pricing.vat import (
    allocate_pro_rata,
    compute_totals,
    compute_vat_breakdown,
    vat_from_incl,
)

SCALARS: dict[str, tuple[Callable[..., Decimal], int]] = {
    "display": (quantize_for_display, 2),
    "excl_to_incl": (price_excl_to_incl, 2),
    "derived": (derived_price, 6),
}


def text(value: Decimal, places: int | None = None) -> str:
    value = value.copy_abs() if value.is_zero() else value
    if places is not None:
        return format(value, f".{places}f")
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def calculate(case: dict[str, Any]) -> dict[str, Any]:
    operation, data = case["op"], case["input"]
    if operation in SCALARS:
        function, places = SCALARS[operation]
        return {"value": text(function(*(Decimal(value) for value in data)), places)}
    if operation == "round_trip":
        amount, rate = (Decimal(value) for value in data)
        stored = incl_to_excl(amount, rate)
        return {
            "stored": text(stored, 6),
            "display": text(price_excl_to_incl(stored, rate), 2),
        }
    if operation == "vat":
        lines = [(Decimal(amount), Decimal(rate)) for amount, rate in data["lines"]]
        breakdown = compute_vat_breakdown(lines, prices_include_vat=data["incl"])
        excl, vat, incl = compute_totals(lines, prices_include_vat=data["incl"])
        return {
            "buckets": [
                {
                    "rate": text(rate),
                    "base_excl": text(bucket.base_excl),
                    "vat": text(bucket.vat, 2),
                }
                for rate, bucket in breakdown.items()
            ],
            "totals": [text(excl), text(vat, 2), text(incl)],
            "per_line_vat": (
                [text(vat_from_incl(amount, rate), 2) for amount, rate in lines]
                if data["incl"]
                else None
            ),
        }
    if operation == "allocate":
        total = Decimal(data["total"])
        weights = [Decimal(value) for value in data["weights"]]
        try:
            parts = allocate_pro_rata(total, weights)
        except ValueError:
            return {"error": "ValueError"}
        return {"parts": [text(part) for part in parts]}
    if operation == "cash":
        return {"value": text(coupures_naar_euro(data), 2)}
    raise ValueError(f"Onbekende fixturebewerking: {operation}")


def examples() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    def add(name: str, operation: str, data: Any) -> None:
        cases.append({"id": name, "op": operation, "input": data})

    for name, value in [
        ("below-half", "1.004999"),
        ("positive-half", "1.005"),
        ("negative-half", "-1.005"),
        ("positive-zero", "-0.0001"),
    ]:
        add(name, "display", [value])
    add("excl-positive-half", "excl_to_incl", ["5.50", "0.09"])
    add("excl-negative-half", "excl_to_incl", ["-5.50", "0.09"])
    for name, amount, rate in [
        ("round-trip-nine", "2.00", "0.09"),
        ("round-trip-twentyone", "2.00", "0.21"),
        ("round-trip-one-cent", "0.01", "0.21"),
    ]:
        add(name, "round_trip", [amount, rate])
    for name, amount, discount in [
        ("derived-zero-discount", "1.834862", "0"),
        ("derived-ten-percent", "1.834862", "10"),
        ("derived-positive-micro-half", "0.000001", "50"),
        ("derived-negative-micro-half", "-0.000001", "50"),
    ]:
        add(name, "derived", [amount, discount])
    for name, inclusive, lines in [
        ("vat-regression", False, [["411.78", "0.09"], ["0.61", "0.09"]]),
        (
            "vat-equal-rate-texts",
            False,
            [["0.61", "0.09"], ["0.61", "0.0900"], ["0.61", "0.090"]],
        ),
        (
            "vat-mixed-inclusive",
            True,
            [["1.21", "0.21"], ["30.00", "0"], ["2.00", "0.09"]],
        ),
        ("vat-negative-half", False, [["-0.50", "0.09"]]),
        ("vat-empty", False, []),
        (
            "vat-group-versus-line",
            True,
            [["1.00", "0.09"], ["1.00", "0.09"], ["1.00", "0.09"]],
        ),
    ]:
        add(name, "vat", {"incl": inclusive, "lines": lines})
    for name, total, weights in [
        ("allocate-remainder", "0.10", ["1", "1", "1"]),
        ("allocate-negative-last", "0.02", ["1", "1", "1", "1"]),
        ("allocate-negative-total", "-0.10", ["-1", "-1", "-1"]),
        ("allocate-zero-total", "0", ["0", "0"]),
        ("allocate-cancelling-weights", "0.01", ["-1", "1"]),
        ("allocate-empty", "1", []),
        ("allocate-unrounded-single", "1.234567", ["3"]),
    ]:
        add(name, "allocate", {"total": total, "weights": weights})
    for name, counts in [
        ("cash-small-coins", {"5": 3}),
        ("cash-empty", {}),
        (
            "cash-full-drawer",
            {"5000": 3, "2000": 5, "1000": 4, "100": 7, "20": 4, "1": 3},
        ),
        ("cash-above-safe-cent-sum", {"1": 9007199254740991, "2": 9007199254740991}),
    ]:
        add(name, "cash", counts)
    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        return {
            "schema": "money-proof-v1",
            "cases": [{**case, "expected": calculate(case)} for case in cases],
        }
