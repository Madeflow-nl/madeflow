"""Lees een expliciet gekozen JSON-object zonder stille parsercorrecties."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, NoReturn

from django.core.exceptions import ValidationError


def _unieke_sleutels(paren: list[tuple[str, Any]]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for sleutel, waarde in paren:
        if sleutel in data:
            raise ValidationError("JSON bevat een dubbele objectsleutel.")
        data[sleutel] = waarde
    return data


def _geen_constante(waarde: str) -> NoReturn:
    raise ValidationError("JSON mag geen NaN of Infinity bevatten.")


def _eindig_getal(tekst: str) -> float:
    waarde = float(tekst)
    if not math.isfinite(waarde):
        raise ValidationError("JSON bevat een niet-eindig getal.")
    return waarde


def lees_json_object(pad: Path) -> dict[str, Any]:
    """Geef een object terug of een invoerfout; geen mutaties, normalisatie of netwerkaanroep."""
    try:
        tekst = pad.read_text(encoding="utf-8")
    except UnicodeError as fout:
        raise ValidationError("Bestand is geen geldige UTF-8-tekst.") from fout
    except OSError as fout:
        raise ValidationError("Bestand kon niet worden gelezen.") from fout
    try:
        data = json.loads(
            tekst,
            object_pairs_hook=_unieke_sleutels,
            parse_constant=_geen_constante,
            parse_float=_eindig_getal,
        )
    except json.JSONDecodeError as fout:
        raise ValidationError(
            f"Ongeldige JSON op regel {fout.lineno}, kolom {fout.colno}."
        ) from fout
    except RecursionError as fout:
        raise ValidationError("JSON is te diep genest.") from fout
    except ValueError as fout:
        raise ValidationError("JSON bevat een ongeldig getal.") from fout
    if not isinstance(data, dict):
        raise ValidationError("De JSON-root moet een object zijn.")
    return data
