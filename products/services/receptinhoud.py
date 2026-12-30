"""Inhoud van een recept: opbrengst, ingrediënten en stappen (docs/features/winkelpaginas.md, "Recepten").

Eén bron voor de receptpagina, de ``Recipe``-markup en later de rekenhulp. De inhoud staat als
JSON op het receptproduct (``Product.recept_inhoud``) en komt letterlijk uit de receptbladen.
``valideer_receptinhoud`` laat alleen de vaste vorm door (onbekende sleutels, verkeerde types
of te lange tekst: ``ValidationError``), zodat de pagina nooit op een half record stuit.
"""

from __future__ import annotations

import re
from typing import Any

from django.core.exceptions import ValidationError

from products.models import Product

VERSIE = 1
_KORT = 200
_LANG = 2000

# vorm: sleutel -> (verplicht, soort); soort is "kort", "lang", "bool" of een eigen vorm
_TIP = {"kop": (True, "kort"), "tekst": (True, "lang")}
_INGREDIENT = {"hoeveelheid": (True, "kort"), "naam": (True, "kort")}
_STAP = {
    "tijd": (True, "kort"),
    "titel": (True, "kort"),
    "ingredienten": (True, [_INGREDIENT]),
    "tekst": (True, "lang"),
    "tips": (False, [_TIP]),
    "keuze": (False, "kort"),
    "rust": (False, "bool"),
}
_SECTIE = {
    "kop": (True, "kort"),
    "titel": (True, "kort"),
    "intro": (True, "lang"),
    "stappen": (True, [_STAP]),
    "tips": (False, [_TIP]),
}
_KENMERK = {
    "waarde": (True, "kort"),
    "eenheid": (True, "kort"),
    "label": (True, "kort"),
    "toelichting": (True, "kort"),
}
# tijden als ISO 8601-duur (PT40M, PT32H, P7D), zoals Google ze leest
_TIJDEN = {"bakken": (False, "duur"), "totaal": (False, "duur")}
_RECEPT = {
    "versie": (True, "versie"),
    "ondertitel": (True, "lang"),
    "kenmerken": (True, [_KENMERK]),
    "secties": (True, [_SECTIE]),
    "duur": (False, "kort"),
    "categorie": (False, "kort"),
    "tijden": (False, _TIJDEN),
    "gereedschap": (False, ["kort"]),
    "trefwoorden": (False, ["kort"]),
}
_DUUR = re.compile(r"^P(?!$)(\d+D)?(T(?=\d)(\d+H)?(\d+M)?)?$")


def _toets_tekst(waarde: str, pad: str) -> None:
    if "\x00" in waarde:
        raise ValidationError(f"{pad}: tekst mag geen NUL-teken bevatten.")
    try:
        waarde.encode("utf-8")
    except UnicodeError as fout:
        raise ValidationError(f"{pad}: verwacht opslaanbare UTF-8-tekst.") from fout


def _toets(waarde: Any, soort: Any, pad: str) -> None:
    if isinstance(waarde, str):
        _toets_tekst(waarde, pad)
    if isinstance(soort, list):
        if not isinstance(waarde, list):
            raise ValidationError(f"{pad}: verwacht een lijst.")
        for i, item in enumerate(waarde):
            if isinstance(soort[0], dict):
                _toets_vorm(item, soort[0], f"{pad}[{i}]")
            else:
                _toets(item, soort[0], f"{pad}[{i}]")
    elif isinstance(soort, dict):
        _toets_vorm(waarde, soort, pad)
    elif soort == "duur":
        if not isinstance(waarde, str) or len(waarde) > _KORT or not _DUUR.fullmatch(waarde):
            raise ValidationError(
                f"{pad}: verwacht een duur als PT40M of P7D, maximaal 200 tekens."
            )
    elif soort == "bool":
        if not isinstance(waarde, bool):
            raise ValidationError(f"{pad}: verwacht ja of nee.")
    elif soort == "versie":
        if type(waarde) is not int or waarde != VERSIE:
            raise ValidationError(f"{pad}: verwacht geheel versienummer {VERSIE}.")
    else:
        grens = _KORT if soort == "kort" else _LANG
        if not isinstance(waarde, str) or len(waarde) > grens:
            raise ValidationError(f"{pad}: verwacht tekst van hooguit {grens} tekens.")


def _toets_vorm(data: Any, vorm: dict[str, Any], pad: str) -> None:
    if not isinstance(data, dict):
        raise ValidationError(f"{pad}: verwacht een object.")
    onbekend = set(data) - set(vorm)
    if onbekend:
        raise ValidationError(f"{pad}: onbekende velden.")
    for sleutel, (verplicht, soort) in vorm.items():
        if sleutel not in data:
            if verplicht:
                raise ValidationError(f"{pad}.{sleutel}: ontbreekt.")
            continue
        _toets(data[sleutel], soort, f"{pad}.{sleutel}")


def valideer_receptinhoud(data: Any) -> dict[str, Any]:
    """De inhoud zelf als hij de vaste vorm heeft; anders ``ValidationError``. Leeg mag."""
    if data == {}:
        return {}
    _toets_vorm(data, _RECEPT, "recept")
    if not data["secties"]:
        raise ValidationError("recept.secties: minstens één sectie.")
    gevalideerd: dict[str, Any] = data
    return gevalideerd


def zet_receptinhoud(recept: Product, data: Any) -> None:
    """Sla de inhoud op bij een recept (digitaal product); fail-closed bij een verkeerde vorm."""
    # audit: geen gebruikersactie - aangeroepen door het vulcommando, dat zelf logt
    if not recept.is_digitaal:
        raise ValidationError("Alleen een recept (digitaal product) heeft receptinhoud.")
    recept.recept_inhoud = valideer_receptinhoud(data)
    recept.save(update_fields=["recept_inhoud", "updated_at"])
