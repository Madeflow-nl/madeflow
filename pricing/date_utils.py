"""
Date normalization utilities for WooCommerce data.

Handles various date formats that may appear in WooCommerce meta_data.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

# Timezone for date handling (Europe/Amsterdam)
AMSTERDAM_TZ = ZoneInfo("Europe/Amsterdam")


def normalize_pickup_date(raw_value: Any) -> date | None:
    """Normalize various pickup date inputs to a `date`.

    Supported inputs:
    - date -> date
    - datetime -> date (drops time/tz)
    - unix timestamp (int/float) -> date (UTC)
    - strings:
        * YYYY-MM-DD
        * ISO datetime variants (with 'T', space, 'Z', or offset)
        * European dd-mm-YYYY / dd/mm/YYYY
        * numeric timestamp strings
    Returns None for None/empty/invalid input.
    """
    import re
    from datetime import date

    # None / empty
    if raw_value is None:
        return None
    if isinstance(raw_value, str) and raw_value.strip() == "":
        return None

    # datetime must be checked before date (datetime is a subclass of date)
    if isinstance(raw_value, datetime):
        return raw_value.date()
    if isinstance(raw_value, date):
        return raw_value

    # unix timestamp
    if isinstance(raw_value, int | float):
        # assume seconds
        return datetime.fromtimestamp(raw_value, tz=UTC).date()

    # strings
    if isinstance(raw_value, str):
        s = raw_value.strip()

        # numeric timestamp string (seconds or milliseconds)
        if re.fullmatch(r"\d+", s):
            n = int(s)
            if len(s) >= 13:  # likely ms
                n = n // 1000
            return datetime.fromtimestamp(n, tz=UTC).date()

        # Ambiguous 2-digit/2-digit/year forms: accept both EU (DD-MM-YYYY) and US (MM-DD-YYYY).
        # Heuristic:
        # - if one part > 12, it must be the day
        # - if both <= 12, treat the larger as month and the smaller as day
        #   (so 01-02-2026 and 02-01-2026 both normalize to 2026-02-01)
        m = re.fullmatch(r"(\d{2})[/-](\d{2})[/-](\d{4})", s)
        if m:
            a, b, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))

            if a > 12 and b > 12:
                return None

            if a > 12:
                dd, mm = a, b
            elif b > 12:
                dd, mm = b, a
            else:
                dd, mm = min(a, b), max(a, b)

            try:
                return date(yyyy, mm, dd)
            except ValueError:
                return None

        # YYYY-MM-DD or YYYY/MM/DD
        m = re.fullmatch(r"(\d{4})[/-](\d{2})[/-](\d{2})", s)
        if m:
            yyyy, mm, dd = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                return date(yyyy, mm, dd)
            except ValueError:
                return None

        # ISO-ish datetime strings (with optional Z/offset)
        try:
            # Normalize "Z" to "+00:00" for fromisoformat
            iso = s.replace("Z", "+00:00") if s.endswith("Z") else s
            dt = datetime.fromisoformat(iso)
            return dt.date()
        except ValueError:
            return None

    return None
