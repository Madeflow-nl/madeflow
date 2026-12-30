from __future__ import annotations

import re
from typing import Any

from django.db.models import F, Value
from django.db.models.functions import Replace

_NON_DIGIT = re.compile(r"\D")


def normalize_phone(value: str) -> str:
    """Reduceer een telefoonnummer tot het kale abonnee-nummer.

    Haalt alle niet-cijfers weg en rekent de NL-landcode-/trunk-varianten terug
    naar dezelfde kern, zodat dezelfde lijn in elk format gelijk wordt:

        0612345678      -> 612345678
        +31612345678    -> 612345678
        0031612345678   -> 612345678
        06-12 34 56 78  -> 612345678

    NL-only (ADR-0010); geen poging tot algemene E.164-parsing. Lege of
    cijferloze invoer geeft een lege string terug.
    """
    digits = _NON_DIGIT.sub("", value or "")
    if digits.startswith("0031"):
        return digits[4:]
    if digits.startswith("31") and len(digits) >= 11:
        return digits[2:]
    if digits.startswith("0"):
        return digits[1:]
    return digits


_SCHEIDINGSTEKENS = ("-", " ", "(", ")", "+", ".", "/")


def telefoon_cijfers(veld: str) -> Any:
    """Database-expressie: het telefoonveld zonder scheidingstekens.

    Vergelijk met ``normalize_phone(zoekterm)`` via ``__contains``, zodat
    0612.../+3161.../06-12 34... elkaar vinden ongeacht hoe het nummer is
    opgeslagen of getypt. Sqlite (test) kent geen regexp_replace, vandaar de
    Replace-keten; die dekt elk realistisch NL-format.
    """
    expressie: Any = F(veld)
    for teken in _SCHEIDINGSTEKENS:
        expressie = Replace(expressie, Value(teken), Value(""))
    return expressie
