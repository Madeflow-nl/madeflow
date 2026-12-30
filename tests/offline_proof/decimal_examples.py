"""Pure Decimal-reference; only standard library, no app settings or database."""

from __future__ import annotations

import json
import platform
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Decimal,
    DecimalException,
    localcontext,
)
from typing import Any


def canonical(value: Decimal) -> str:
    if value == 0:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def calculate(case: dict[str, Any]) -> dict[str, str]:
    try:
        with localcontext() as context:
            context.prec = 28
            context.rounding = ROUND_HALF_EVEN
            value = Decimal(case["start"])
            for step in case["steps"]:
                operand = Decimal(step.get("value", "0"))
                operation = step["op"]
                if operation == "add":
                    value += operand
                elif operation == "sub":
                    value -= operand
                elif operation == "mul":
                    value *= operand
                elif operation == "div":
                    value /= operand
                elif operation == "quantize":
                    mode = ROUND_HALF_UP if step["mode"] == "HALF_UP" else ROUND_HALF_EVEN
                    value = value.quantize(Decimal(1).scaleb(-step["scale"]), rounding=mode)
                else:
                    raise ValueError("Unknown oracle operation")
            if "format" in case:
                value = Decimal(0) if value == 0 else value
                return {"value": format(value, f'.{case["format"]}f')}
            return {"value": canonical(value)}
    except DecimalException as error:
        code = (
            "DIVISION_BY_ZERO" if type(error).__name__ == "DivisionByZero" else "INVALID_OPERATION"
        )
        return {"error": code}


def examples() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []
    for value in ["1.004999", "1.005", "1.005001", "2.675", "2.685", "0.005", "0.0001"]:
        for sign in ["", "-"]:
            for mode in ["HALF_UP", "HALF_EVEN"]:
                cases.append(
                    {
                        "id": f"tie-{sign}{value}-{mode}",
                        "start": sign + value,
                        "steps": [{"op": "quantize", "scale": 2, "mode": mode}],
                        "format": 2,
                    }
                )
    cases += [
        {
            "id": "lower-times-one",
            "start": "1e-256",
            "steps": [{"op": "mul", "value": "1.0"}],
        },
        {
            "id": "lower-divide-one",
            "start": "1e-256",
            "steps": [{"op": "div", "value": "1"}],
        },
        {
            "id": "lower-negative",
            "start": "-1e-256",
            "steps": [{"op": "div", "value": "-1"}],
        },
        {"id": "lower-equivalent-input", "start": "1.0e-256", "steps": []},
        {
            "id": "upper-times-one",
            "start": "10e256",
            "steps": [{"op": "mul", "value": "1.0"}],
        },
        {
            "id": "upper-divide-one",
            "start": "10e256",
            "steps": [{"op": "div", "value": "1"}],
        },
        {
            "id": "sixth-times-three",
            "start": "1",
            "steps": [{"op": "div", "value": "6"}, {"op": "mul", "value": "3"}],
        },
        {
            "id": "carry",
            "start": "9999999999999999999999999999",
            "steps": [{"op": "add", "value": "0.5"}],
        },
        {"id": "division-zero", "start": "1", "steps": [{"op": "div", "value": "0"}]},
        {"id": "zero-zero", "start": "0", "steps": [{"op": "div", "value": "0"}]},
        {
            "id": "quantize-overflow",
            "start": "9999999999999999999999999999",
            "steps": [{"op": "quantize", "scale": 2, "mode": "HALF_UP"}],
        },
        {
            "id": "cancellation",
            "start": "123456789012345678901234567890",
            "steps": [{"op": "sub", "value": "123456789012345678901234567889"}],
        },
        {
            "id": "small-scale",
            "start": "1e-80",
            "steps": [{"op": "div", "value": "7"}, {"op": "mul", "value": "1e79"}],
        },
        {
            "id": "negative-scale",
            "start": "1250",
            "steps": [{"op": "quantize", "scale": -2, "mode": "HALF_EVEN"}],
        },
    ]
    for index in range(1, 65):
        left = f'{"-" if index % 2 else ""}{index * 7919}.{index:06d}'
        right = f'{"-" if index % 3 == 0 else ""}{index * 17 + 1}.{65 - index:04d}'
        for operation in ["add", "sub", "mul", "div"]:
            cases.append(
                {
                    "id": f"sample-{index}-{operation}",
                    "start": left,
                    "steps": [
                        {"op": operation, "value": right},
                        {"op": "mul", "value": "1.075"},
                    ],
                }
            )
    return {
        "schema": "decimal-proof-v1",
        "python": platform.python_version(),
        "precision": 28,
        "rounding": "HALF_EVEN",
        "cases": [{**case, "expected": calculate(case)} for case in cases],
    }


if __name__ == "__main__":
    print(json.dumps(examples(), separators=(",", ":"), allow_nan=False))
