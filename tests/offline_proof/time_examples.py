"""Amsterdamse kalender- en UTC-intervalreferenties, geen Django-querynabootsing."""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ZONE = "Europe/Amsterdam"


def micros(value: datetime) -> int:
    delta = value.astimezone(UTC) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def label(value: int, zone: ZoneInfo) -> dict[str, Any]:
    local = (EPOCH + timedelta(microseconds=value)).astimezone(zone)
    offset = local.utcoffset()
    assert offset is not None
    return {
        "instant": str(value),
        "day": local.date().isoformat(),
        "clock": local.time().isoformat(timespec="microseconds"),
        "offset_seconds": offset.days * 86400 + offset.seconds,
    }


def window(name: str, lower: int | None, upper: int, values: list[int]) -> dict[str, Any]:
    return {
        "id": name,
        "input": {
            "op": "window",
            "from": str(lower) if lower is not None else None,
            "until": str(upper),
            "instants": [str(value) for value in values],
        },
        "expected": {
            "inside": [(lower is None or value > lower) and value <= upper for value in values]
        },
    }


def day_cases(day_text: str, zone: ZoneInfo) -> list[dict[str, Any]]:
    day = date.fromisoformat(day_text)
    # Afzonderlijke lokale middernachten eerst UTC: datetime met dezelfde tzinfo rekent wandtijd.
    start = micros(datetime.combine(day, time.min, tzinfo=zone))
    end = micros(datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone))
    values = [start - 1, start, start + 1, end - 1, end, end + 1]
    if day_text == "2026-10-25":
        values += [
            micros(datetime.fromisoformat(value))
            for value in ["2026-10-25T00:30:00Z", "2026-10-25T01:30:00Z"]
        ]
    if day_text == "2026-03-29":
        values += [
            micros(datetime.fromisoformat(value))
            for value in ["2026-03-29T00:59:59.999999Z", "2026-03-29T01:00:00Z"]
        ]
    return [
        {
            "id": "day-" + day_text,
            "input": {
                "op": "day",
                "day": day_text,
                "zone": ZONE,
                "instants": [str(value) for value in values],
            },
            "expected": {
                "start": str(start),
                "end": str(end),
                "duration_us": str(end - start),
                "inside": [start <= value < end for value in values],
                "labels": [label(value, zone) for value in values],
            },
        },
        window("day-as-cash-" + day_text, start, end, values),
    ]


def examples() -> dict[str, Any]:
    path = Path("/usr/share/zoneinfo/Europe/Amsterdam")
    raw = path.read_bytes()  # Ontbreken faalt; geen host-/netwerk-/packagefallback.
    zone = ZoneInfo.from_file(io.BytesIO(raw), key=ZONE)
    days = [
        "1969-12-31",
        "2016-11-04",
        "2024-02-29",
        "2026-03-28",
        "2026-03-29",
        "2026-03-30",
        "2026-10-24",
        "2026-10-25",
        "2026-10-26",
        "2026-11-04",
        "2026-07-01",
        "2026-12-31",
    ]
    cases = [case for day in days for case in day_cases(day, zone)]
    base = micros(datetime(2026, 11, 4, 12, tzinfo=UTC))
    values = [base + index for index in range(6)]
    cases += [
        window("microseconds", base + 1, base + 3, values),
        window("adjacent", base + 3, base + 5, values),
        window("no-lower-bound", None, base + 3, values),
        window("equal-bounds", base + 3, base + 3, values),
        window("reversed-bounds", base + 5, base + 1, values),
        window("negative-microseconds", -2, 0, [-3, -2, -1, 0, 1]),
    ]
    return {
        "schema": "time-proof-v1",
        "timezone": {
            "name": ZONE,
            "source": str(path),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "parser": "ZoneInfo.from_file",
        },
        "cases": cases,
    }
