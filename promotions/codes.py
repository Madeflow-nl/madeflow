"""Eén normalisatie voor actiecodes: opslaan en opzoeken gebruiken dezelfde vorm."""

from __future__ import annotations

import re

PROMO_CODE_PATTERN = re.compile(r"^[A-Z0-9]{3,32}$")


def normalize_promo_code(raw: str) -> str:
    """Hoofdletters, zonder spaties en streepjes; overige tekens blijven staan voor de check."""
    return re.sub(r"[\s\-]+", "", raw or "").upper()
