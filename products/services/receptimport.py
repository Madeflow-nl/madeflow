"""Lees en plan volledige receptbestanden vóór enige productopslag."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError

from core.models import Tenant
from core.services.json_import import lees_json_object
from products.models import Product
from products.services.receptinhoud import valideer_receptinhoud
from products.services.receptkoppeling import valideer_receptproducten


def _tekst(waarde: Any, pad: str) -> None:
    if not isinstance(waarde, str) or "\x00" in waarde:
        raise ValidationError(f"{pad}: verwacht tekst zonder NUL-teken.")
    try:
        waarde.encode("utf-8")
    except UnicodeError as fout:
        raise ValidationError(f"{pad}: verwacht opslaanbare UTF-8-tekst.") from fout


def _lees_regels(tenant: Tenant, pad: Path, veld: str) -> list[tuple[Product, dict[str, Any]]]:
    # Eerst complete bestandsvorm en doelset; de caller valideert daarna alle domeininhoud.
    data = lees_json_object(pad)
    if set(data) - {"recepten", "_uitleg"} or not isinstance(data.get("recepten"), dict):
        raise ValidationError("Verwacht recepten als object en optioneel _uitleg als tekst.")
    _tekst(data.get("_uitleg", ""), "_uitleg")
    regels: dict[int, dict[str, Any]] = {}
    for key, rij in data["recepten"].items():
        # ActivityLog.target_id is 32-bit, ook al gebruikt Product een BigAutoField.
        if len(key) > 10 or not re.fullmatch(r"[1-9][0-9]*", key) or int(key) > 2**31 - 1:
            raise ValidationError(
                "recepten: sleutels moeten canonieke positieve 32-bit integer-ID's zijn."
            )
        nodig = {"naam", veld}
        toegestaan = nodig | ({"bron"} if veld == "recept" else set())
        if not isinstance(rij, dict) or not nodig <= rij.keys() or rij.keys() - toegestaan:
            raise ValidationError(f"recepten[{key}]: onjuiste velden of objectvorm.")
        _tekst(rij["naam"], f"recepten[{key}].naam")
        if "bron" in rij:
            _tekst(rij["bron"], f"recepten[{key}].bron")
        regels[int(key)] = rij
    doelen = {
        p.pk: p for p in Product.objects.for_tenant(tenant).filter(pk__in=regels, is_digitaal=True)
    }
    if doelen.keys() != regels.keys():
        raise ValidationError("Een recept bestaat niet bij deze bakkerij of is niet digitaal.")
    return [(doelen[pk], rij) for pk, rij in regels.items()]


def laad_receptinhoud(tenant: Tenant, pad: Path) -> list[tuple[Product, dict[str, Any]]]:
    """Geef volledig gevalideerde doelen/inhoud terug; een lege inhoud blijft verwijdering."""
    plannen = _lees_regels(tenant, pad, "recept")
    for _, regel in plannen:
        valideer_receptinhoud(regel["recept"])
    return plannen


def laad_receptkoppelingen(tenant: Tenant, pad: Path) -> list[tuple[Product, dict[str, Any]]]:
    """Controleer alle koppelregels voor preview of apply, vóór de eerste mutatie."""
    plannen = _lees_regels(tenant, pad, "producten")
    for recept, regel in plannen:
        regel["producten"] = valideer_receptproducten(recept, regel["producten"])
    return plannen
