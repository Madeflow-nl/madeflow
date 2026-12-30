"""Regel "leeg vel": de lijst van een recept dat nog leeg is, als eindstand (besluit productowner 10 dec
2026, "1a"; wortels W1 en W2 van de stand recepturen 10 dec).

Een nieuw recept is een leeg recept met de lijst van het scherm (``sla_getypt_op``); een opgeslagen
recept zonder regels, koppels en basisdeeg is ook een leeg vel. Tot de eerste opslag met regels
geldt hier één uitzondering op de regeltabel, verder rekent alles via ``pas_toe``:

1. Koppels en regels van subrecepten (``kind``) in klikvolgorde (het scherm zet een gekozen leeg
   subrecept meteen als koppel in de lijst; het koppel volgt zijn regels, besluit 2a).
2. De eigen regels als eindstand: per regel het laatst getypte getal, het laatst gekozen
   ingrediënt, weekwater, de volgorde en of hij weg is. Een gewicht blijft dat gewicht; een
   percentage op een regel die geen meel is, is dat deel van het meel in gram (het meel blijft,
   de batch groeit); een percentage op meel is dat deel van al het meel (zonder meel in gram
   weegt zo'n regel 0 g). Zo gaan ze als grammen door ``pas_toe`` (G3).
3. Met meel wordt het een procentdeeg (``stuk.naar_procent``).
4. De productievelden (per batch, batch, aantal, verlies) en alles wat erna getypt is, in
   klikvolgorde via de gewone weg, net als bij een bestaand recept: een regel ná de batch blijft
   het getypte gewicht en de batch groeit mee (koude blik f87a5ff34 M1, akkoord productowner 10 dec op
   1a). Een productieveld vóór het eerste gewicht wacht tot dat gewicht er is: een batch vóór de
   eerste regel zet die regel (bakkersproef hertest C, rood 4). Verlies onder 100 % zoals overal
   (G6).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from recipes.constants import IngredientCategory, Rekenwijze
from recipes.services.calc.pas_toe.vorm import Vorm

HONDERD = Decimal(100)
NUL = Decimal(0)
PRODUCTIE = frozenset({"batch", "aantal", "productieverlies", "bakverlies", "per_batch"})
# Wat een eigen regel raakt (zonder ``kind``).
_REGELVELDEN = frozenset(
    {"nieuwe_regel", "regel", "verwijder_regel", "weekwater", "volgorde", "wissel"}
)


@dataclass
class _Rij:
    ingredient: int
    meel: bool
    gram: Decimal | None = None
    pct: Decimal | None = None
    weekwater: bool = False


def is_leeg(vorm: Vorm) -> bool:
    """Is *vorm* een leeg vel: geen regels, geen koppels, geen basisdeeg?"""
    return vorm.basisdeeg is None and not vorm.regels and not vorm.koppels


def _ongeldig() -> ValidationError:
    return ValidationError(_("Ongeldige invoer."))


def _getal(g: dict[str, Any]) -> tuple[Decimal | None, Decimal | None]:
    """(gram, pct) van een getypt veld; kg is 1000 g."""
    waarde = Decimal(g["waarde"])
    if g["eenheid"] == "pct":
        return None, waarde
    return (waarde * 1000 if g["eenheid"] == "kg" else waarde), None


def _eindstand(
    regelwijzigingen: list[dict[str, Any]], ingredienten: dict[int, Any]
) -> tuple[dict[str, _Rij], list[str]]:
    """De eigen regels zoals ze aan het eind van de lijst staan, en hun volgorde."""
    rijen: dict[str, _Rij] = {}
    volgorde: list[str] = []
    for g in regelwijzigingen:
        veld, sleutel = g["veld"], str(g["sleutel"])
        if veld == "nieuwe_regel":
            ingredient = ingredienten.get(g["ingredient"])
            if ingredient is None or sleutel in rijen:
                raise _ongeldig()
            rijen[sleutel] = _Rij(ingredient.pk, ingredient.category == IngredientCategory.BLOEM)
            volgorde.append(sleutel)
        rij = rijen.get(sleutel)
        if rij is None:
            raise _ongeldig()
        if veld in ("nieuwe_regel", "regel"):
            rij.gram, rij.pct = _getal(g)
        elif veld == "verwijder_regel":
            del rijen[sleutel]
            volgorde.remove(sleutel)
        elif veld == "weekwater":
            rij.weekwater = bool(g["waarde"])
        elif veld == "volgorde":
            volgorde.remove(sleutel)
            volgorde.insert(max(int(g["waarde"]), 0), sleutel)
        elif veld == "wissel":
            ingredient = ingredienten.get(g["ingredient"])
            if ingredient is None:
                raise _ongeldig()
            rij.ingredient = ingredient.pk
            rij.meel = ingredient.category == IngredientCategory.BLOEM
    return rijen, volgorde


def _grammen(rijen: dict[str, _Rij]) -> dict[str, Decimal]:
    """Per regel het gewicht op het lege vel (besluit 1a)."""
    meel_gram = sum((r.gram for r in rijen.values() if r.meel and r.gram is not None), NUL)
    meel_pct = sum((r.pct for r in rijen.values() if r.meel and r.pct is not None), NUL)
    meel = (
        meel_gram * HONDERD / (HONDERD - meel_pct) if meel_gram > 0 and meel_pct < HONDERD else NUL
    )
    return {
        s: (r.gram if r.gram is not None else (r.pct or NUL) * meel / HONDERD)
        for s, r in rijen.items()
    }


def _weegt(g: dict[str, Any]) -> bool:
    """Is dit een eigen regel met een getypt gewicht boven 0 ("de eerste regel" van rood 4)? Een
    gewicht in een subrecept telt niet: dat is voorbereiding, de batch is het hele deeg."""
    return (
        not g.get("kind")
        and g["veld"] in ("nieuwe_regel", "regel")
        and g.get("eenheid") in ("g", "kg")
        and Decimal(g["waarde"]) > 0
    )


def _knip(getypt: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(het vel, de rest): het vel is wat als eindstand telt, de rest gaat in klikvolgorde.

    De rest begint bij het eerste productieveld na de eerste regel met gewicht. Staat er een
    productieveld vóór die regel, dan wacht het op die regel: de rest begint dan direct erna, met die
    productievelden voorop (rood 4: batch 2,2 kg, dan bloem 1000 g geeft bloem 2,2 kg)."""
    eerste = next((i for i, g in enumerate(getypt) if _weegt(g)), None)
    if eerste is None:
        return [g for g in getypt if g["veld"] not in PRODUCTIE], [
            g for g in getypt if g["veld"] in PRODUCTIE
        ]
    vooraf = [g for g in getypt[:eerste] if g["veld"] in PRODUCTIE]
    knip = (
        eerste + 1
        if vooraf
        else next(
            (i for i, g in enumerate(getypt) if i > eerste and g["veld"] in PRODUCTIE), len(getypt)
        )
    )
    return [g for g in getypt[:knip] if g["veld"] not in PRODUCTIE], vooraf + getypt[knip:]


def als_eindstand(
    vorm: Vorm,
    getypt: list[dict[str, Any]],
    ingredienten: dict[int, Any],
    toepassen: Callable[[Vorm, list[dict[str, Any]], dict[str, Any]], Vorm],
) -> Vorm:
    """De vorm van het lege vel *vorm* na de lijst *getypt* (zie de moduledocstring).

    *toepassen*: de gewone weg van een lijst door ``pas_toe`` (``recept_getypt``), met de
    tijdelijke sleutels die over beide delen gedeeld worden.

    Raises:
        ValidationError: een sleutel die niet in deze lijst bestaat, een ingrediënt van een andere
            bakkerij, of de melding van een tak.
    """
    from recipes.services.calc.pas_toe.stuk import naar_procent

    vel, rest = _knip(getypt)
    koppels = [g for g in vel if g.get("kind") or g["veld"] not in _REGELVELDEN]
    regels = [g for g in vel if not g.get("kind") and g["veld"] in _REGELVELDEN]
    rijen, volgorde = _eindstand(regels, ingredienten)
    grammen = _grammen(rijen)
    # Een regel van 0 g pas na een regel met gewicht (een recept zonder gewicht kan niet, V-rest0);
    # daarna de volgorde zoals de bakker hem ziet.
    erin = sorted(volgorde, key=lambda s: grammen[s] <= 0)
    als_gram = [
        {
            "veld": "nieuwe_regel",
            "sleutel": s,
            "waarde": str(grammen[s]),
            "eenheid": "g",
            "ingredient": rijen[s].ingredient,
        }
        for s in erin
    ]
    if erin != volgorde:
        als_gram += [
            {"veld": "volgorde", "sleutel": s, "waarde": plek, "eenheid": ""}
            for plek, s in enumerate(volgorde)
        ]
    als_gram += [
        {"veld": "weekwater", "sleutel": s, "waarde": 1, "eenheid": ""}
        for s in volgorde
        if rijen[s].weekwater
    ]
    # Leeg begint in gram, zonder batch: de regels en koppels zijn hun eigen gewicht (G3).
    vorm = replace(vorm, rekenwijze=Rekenwijze.GRAM, batch_g=None)
    sleutels: dict[str, Any] = {}
    vorm = naar_procent(toepassen(vorm, koppels + als_gram, sleutels))
    return toepassen(vorm, rest, sleutels) if rest else vorm
