"""Echte geselecteerde kortingsfunctie op immutable waarden, zonder Django-modelstubs."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, DecimalException, localcontext
from importlib import import_module
from typing import Any, cast


@dataclass(frozen=True)
class AccountValue:
    discount_percentage: Decimal | None


def text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if value.is_zero():
        return "0"
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def examples() -> dict[str, Any]:
    module = import_module("proof_pricing_discount")
    function = cast(
        Callable[[Decimal | None, AccountValue | None], Decimal | None],
        module.apply_account_discount,
    )
    inputs: list[tuple[str, str | None, str | None, bool]] = [
        ("no-account", "1.234567", None, False),
        ("no-amount", None, "5", True),
        ("no-percentage", "1.234567", None, True),
        ("zero-discount", "1.005", "0", True),
        ("negative-zero", "1.005", "-0.00", True),
        ("existing-example", "2.55", "5", True),
        ("negative-clamp", "1.005", "-1", True),
        ("upper-clamp", "2.55", "150", True),
        ("hundred-percent", "2.55", "100", True),
        ("half-even-down", "0.05", "50", True),
        ("half-even-up", "0.07", "50", True),
        ("negative-half", "-0.05", "50", True),
        ("zero-amount", "0", "5", True),
        ("six-decimals", "1.234567", "5", True),
        ("effective-group-price", "8.50", "5", True),
        ("quantize-overflow", "9999999999999999999999999999", "1", True),
    ]
    cases: list[dict[str, Any]] = []
    with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
        for name, amount, percentage, has_account in inputs:
            account = AccountValue(Decimal(percentage) if percentage is not None else None)
            try:
                result = function(
                    Decimal(amount) if amount is not None else None,
                    account if has_account else None,
                )
                expected = {"value": text(result)}
            except DecimalException:
                expected = {"error": "INVALID_OPERATION"}
            cases.append(
                {
                    "id": name,
                    "input": {
                        "amount": amount,
                        "account": ({"discount_percentage": percentage} if has_account else None),
                    },
                    "expected": expected,
                }
            )
    return {
        "schema": "account-discount-proof-v1",
        "selection": {
            "module": module.apply_account_discount.__module__,
            "file": module.apply_account_discount.__code__.co_filename,
            "line": module.apply_account_discount.__code__.co_firstlineno,
            "globals": sorted(name for name in vars(module) if not name.startswith("__")),
            "forbiddenModules": sorted(
                name
                for name in sys.modules
                if name == "django"
                or name.startswith("django.")
                or name in ("core.models", "products.models")
            ),
        },
        "cases": cases,
    }
