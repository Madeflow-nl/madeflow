"""Takken die niets rekenen: weekwater, de volgorde van de regels (plan oude invoer weg, O1) en een
ander ingrediënt op een regel (O2a).

Het receptscherm stuurt ook deze bedoelingen als wijziging; de grammen en procenten blijven
precies zoals ze waren. Een regel van een subrecept met één ouder (``kind_id``) gaat in dat kind,
zoals ``V-kindregel``; een gedeeld subrecept weigert hier net zo.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import Any

from recipes.constants import Rekenwijze
from recipes.services.calc.pas_toe import som
from recipes.services.calc.pas_toe.subrecept import GEDEELD
from recipes.services.calc.pas_toe.vorm import (
    MEEL_NODIG,
    Geweigerd,
    Vorm,
    ZetIngredient,
    ZetVolgorde,
    ZetWeekwater,
)

NIET_GEVONDEN = "Deze regel staat niet in het recept."


def _in(
    vorm: Vorm, kind_id: int | None, doe: Callable[[Vorm], Vorm | Geweigerd]
) -> Vorm | Geweigerd:
    """*doe* op het recept zelf, of op subrecept *kind_id* (met één ouder) binnen de vorm."""
    if kind_id is None:
        return doe(vorm)
    koppel = next((k for k in vorm.koppels if k.kind_id == kind_id), None)
    kind = next((v for v in vorm.kinderen if v.recept_id == kind_id), None)
    if koppel is None or kind is None or kind.tenant_id != vorm.tenant_id:
        return Geweigerd("Weekwater", "Dit subrecept staat niet in het recept.")
    if koppel.ouders > 1:
        return Geweigerd("Weekwater", GEDEELD)
    nieuw = doe(kind)
    if isinstance(nieuw, Geweigerd):
        return nieuw
    return replace(vorm, kinderen=tuple(nieuw if v is kind else v for v in vorm.kinderen))


def zet_weekwater(vorm: Vorm, w: ZetWeekwater) -> Vorm | Geweigerd:
    """Weekwater: de vlag op de regel; geen getal verandert."""

    def doe(v: Vorm) -> Vorm | Geweigerd:
        if all(r.sleutel != w.sleutel for r in v.regels):
            return Geweigerd("Weekwater", NIET_GEVONDEN)
        regels = tuple(
            replace(r, is_weekwater=w.aan) if r.sleutel == w.sleutel else r for r in v.regels
        )
        return replace(v, regels=regels)

    return _in(vorm, w.kind_id, doe)


def zet_volgorde(vorm: Vorm, w: ZetVolgorde) -> Vorm | Geweigerd:
    """Volgorde: de regel naar zijn nieuwe plek, de andere schuiven op; geen getal verandert."""

    def doe(v: Vorm) -> Vorm | Geweigerd:
        rij = sorted(v.regels, key=lambda r: r.volgorde)
        regel = next((r for r in rij if r.sleutel == w.sleutel), None)
        if regel is None:
            return Geweigerd("Volgorde", NIET_GEVONDEN)
        rij.remove(regel)
        rij.insert(max(0, min(w.positie, len(rij))), regel)
        plek = {r.sleutel: i for i, r in enumerate(rij)}
        return replace(v, regels=tuple(replace(r, volgorde=plek[r.sleutel]) for r in v.regels))

    return _in(vorm, w.kind_id, doe)


def _getal(r: Any) -> Decimal:
    return r.getal if r.getal is not None else som.NUL


def _schaal(v: Vorm, f: Decimal) -> Vorm:
    """Elk percentage (regels en procentkoppels) maal *f*; het grootste meel vangt de afronding,
    zodat het meel precies 100 % is."""
    regels = [replace(r, getal=som.pct(_getal(r) * f)) for r in v.regels]
    meelregels = [r for r in regels if r.is_flour]
    grootste = max(meelregels, key=_getal)
    verschil = som.HONDERD - sum((_getal(r) for r in meelregels), som.NUL)
    regels = [replace(r, getal=_getal(r) + verschil) if r is grootste else r for r in regels]
    koppels = tuple(
        replace(k, getal=som.pct(_getal(k) * f)) if k.rekenwijze == Rekenwijze.PCT else k
        for k in v.koppels
    )
    return replace(v, regels=tuple(regels), koppels=koppels)


def _meel_op_honderd(v: Vorm) -> Vorm | Geweigerd:
    """Een procentdeeg waarvan het meel door een wissel niet meer 100 % is: elk percentage door
    dezelfde factor, zodat het meel weer 100 % is en elk gewicht gelijk blijft (koude blik
    7f7b4953d, M3: Zout naar Speltmeel bewaarde 102 % meel, het scherm toonde 98,04 %). Geen meel
    meer: weigeren (wacht op ander meel in dezelfde reeks)."""
    if v.basisdeeg is not None or v.rekenwijze != Rekenwijze.PCT:
        return v
    v = som.normaliseer(v)
    meel = sum((_getal(r) for r in v.regels if r.is_flour), som.NUL)
    if meel <= 0:
        return Geweigerd("Ingredient", MEEL_NODIG)
    return v if meel == som.HONDERD else _schaal(v, som.HONDERD / meel)


def zet_ingredient(vorm: Vorm, w: ZetIngredient) -> Vorm | Geweigerd:
    """Ingredient: het ingrediënt van de regel wisselt, zijn getal en plek blijven; meel volgt het
    nieuwe ingrediënt. Hetzelfde ingrediënt twee keer in één deeg mag (water in twee delen).
    Wisselt de meelvlag in een procentdeeg, dan blijven de gewichten en volgen de procenten
    (``_meel_op_honderd``)."""

    def doe(v: Vorm) -> Vorm | Geweigerd:
        regel = next((r for r in v.regels if r.sleutel == w.sleutel), None)
        if regel is None:
            return Geweigerd("Ingredient", NIET_GEVONDEN)
        regels = tuple(
            (
                replace(r, ingredient_id=w.ingredient_id, is_flour=w.is_flour)
                if r.sleutel == w.sleutel
                else r
            )
            for r in v.regels
        )
        nieuw = replace(v, regels=regels)
        return nieuw if regel.is_flour == w.is_flour else _meel_op_honderd(nieuw)

    return _in(vorm, w.kind_id, doe)
