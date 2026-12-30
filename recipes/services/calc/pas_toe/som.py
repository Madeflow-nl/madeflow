"""Wat de takken delen: de noemer waartegen de procenten gelden en de gewichten daaruit.

Procentdeeg: de noemer is het meel, ``batch = noemer x som% / 100``. Variant (V-variant): de noemer
is het meel van het basisdeeg; het basisdeeg is de rest en weegt ``noemer / meel_per_gram``, zoals
``engine._borrow_basisdeeg_ratios``. Basisdeeg zonder meel (V-variant-zm): de noemer is het hele
basisdeeg. Een oud vast gewicht telt als gram bovenop de som (``vaste_gewichten._variantstand``)
tot ``normaliseer`` er een percentage van maakt.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal

from recipes.constants import Rekenwijze
from recipes.services.calc.pas_toe.vorm import KoppelVorm, Sleutel, Vorm

Q4 = Decimal("0.0001")
Q7 = Decimal("0.0000001")
Q2 = Decimal("0.01")
HONDERD = Decimal(100)
NUL = Decimal(0)
EEN = Decimal(1)


def pct(waarde: Decimal) -> Decimal:
    return waarde.quantize(Q4, rounding=ROUND_HALF_UP)


def gram(waarde: Decimal) -> Decimal:
    return waarde.quantize(Q2, rounding=ROUND_HALF_UP)


def pct_getypt(waarde: Decimal, fijn: bool) -> Decimal:
    """Een percentage uit een getypte gram: op 4 decimalen, of (``fijn``: getypt bij N keer het
    recept) op 7, zodat de gram ook in een groot deeg op 0,0001 g terugkomt (VOOR_PO 15)."""
    return waarde.quantize(Q7, rounding=ROUND_HALF_UP) if fijn else pct(waarde)


def is_fijn(vorm: Vorm) -> bool:
    """Bewaart *vorm* iets fijner dan vroeger: een batch onder 0,01 g, een gram onder 0,01 g of
    een procent op meer dan 4 decimalen (getypt bij N keer het recept, VOOR_PO 15)."""
    if vorm.batch_g is not None and gram(Decimal(vorm.batch_g)) != vorm.batch_g:
        return True
    for r in vorm.regels:
        rond = gram if vorm.rekenwijze == Rekenwijze.GRAM or r.vast else pct
        if r.getal is not None and rond(r.getal) != r.getal:
            return True
    for k in vorm.koppels:
        rond = gram if k.rekenwijze == Rekenwijze.GRAM else pct
        if k.getal is not None and rond(k.getal) != k.getal:
            return True
    return False


def batch(waarde: Decimal, vorm: Vorm, fijn: bool = False) -> Decimal:
    """De batch van *vorm* (de nieuwe stand) zoals hij bewaard wordt. Met een fijne waarde in het
    recept of net fijn getypt (*fijn*) op 0,0001 g, zodat de batch de exacte som van zijn regels
    is en N keer het recept op de exacte batch rekent (water op 37x schoof 0,03 g mee met een batch
    op 0,01 g; de productowner 9 dec "1a"). Anders op 0,01 g zoals vroeger: dan krijgt een gewoon recept
    geen ruis uit de vierde decimaal van een procent (300 g blijft 300, niet 299,9999)."""
    return pct(waarde) if fijn or is_fijn(vorm) else gram(waarde)


def zelfde_batch(oud: Decimal | None, nieuw: Decimal | None) -> bool:
    """Dezelfde batch op de afronding van het scherm (0,01 g): een fijn bewaarde batch die
    afgerond terugkomt (682,1834 als 682,18) is geen wijziging, zoals G8 bij een regel."""
    if oud is None or nieuw is None:
        return oud is nieuw
    return gram(Decimal(oud)) == gram(Decimal(nieuw))


def gram_getypt(waarde: Decimal, fijn: bool) -> Decimal:
    """Een getypte gram zoals hij bewaard wordt: op 0,01 g, of (``fijn``: getypt bij N keer het
    recept en door N gedeeld) op 0,0001 g, zodat N keer weer het getypte getal is."""
    return pct(waarde) if fijn else gram(waarde)


def zelfde_gram(oud: Decimal, nieuw: Decimal, fijn: bool) -> bool:
    """G8: dezelfde gram op de afronding waarop hij bewaard wordt (``gram_getypt``)."""
    return gram_getypt(oud, fijn) == gram_getypt(nieuw, fijn)


def bewaar(waarde: Decimal) -> Decimal:
    """Een bewaarde gram die niet getypt is: op 0,01 g, of op 0,0001 g als hij fijner bewaard
    was (eerder getypt bij N keer); zo rondt een andere wijziging hem niet af."""
    return gram(waarde) if gram(waarde) == waarde else pct(waarde)


def is_procent(vorm: Vorm) -> bool:
    """Een deeg waarin de regels percentages zijn: met meel, of een variant."""
    return vorm.basisdeeg is not None or vorm.rekenwijze == Rekenwijze.PCT


def is_rest(koppel: KoppelVorm) -> bool:
    return koppel.rekenwijze == Rekenwijze.REST


def koppel_vast(koppel: KoppelVorm) -> bool:
    return koppel.rekenwijze == Rekenwijze.GRAM


def rest_pct(vorm: Vorm) -> Decimal:
    """Het basisdeeg als percentage van de noemer (0 zonder basisdeeg)."""
    if vorm.basisdeeg is None:
        return NUL
    per_gram = vorm.basisdeeg.meel_per_gram
    if per_gram is None or per_gram <= 0:
        return HONDERD
    return HONDERD / per_gram


def som_pct(vorm: Vorm) -> Decimal:
    regels = sum((r.getal or NUL for r in vorm.regels if not r.vast), NUL)
    koppels = sum(
        (k.getal or NUL for k in vorm.koppels if not is_rest(k) and not koppel_vast(k)), NUL
    )
    return regels + koppels


def vast_gram(vorm: Vorm) -> Decimal:
    regels = sum((r.getal or NUL for r in vorm.regels if r.vast), NUL)
    return regels + sum((k.getal or NUL for k in vorm.koppels if koppel_vast(k)), NUL)


def noemer(vorm: Vorm) -> Decimal:
    deel = (som_pct(vorm) + rest_pct(vorm)) / HONDERD
    over = (vorm.batch_g or NUL) - vast_gram(vorm)
    if deel <= 0 or over <= 0:
        return NUL
    return over / deel


def batch_uit(vorm: Vorm, n: Decimal, fijn: bool = False) -> Decimal:
    return batch(n * (som_pct(vorm) + rest_pct(vorm)) / HONDERD + vast_gram(vorm), vorm, fijn)


def koppel_grammen(vorm: Vorm) -> dict[Sleutel, Decimal]:
    """Per koppel (niet het basisdeeg als rest) het gewicht op de batch (onafgerond)."""
    if not is_procent(vorm):
        return {k.sleutel: k.getal or NUL for k in vorm.koppels if not is_rest(k)}
    n = noemer(vorm)
    return {
        k.sleutel: (k.getal or NUL) if koppel_vast(k) else (k.getal or NUL) * n / HONDERD
        for k in vorm.koppels
        if not is_rest(k)
    }


def normaliseer(vorm: Vorm) -> Vorm:
    """K1: in een procentdeeg wordt elk vast gewicht een percentage van de noemer; de grammen en
    de batch blijven gelijk. Zonder vaste gewichten: dezelfde vorm."""
    if not is_procent(vorm) or not (
        any(r.vast for r in vorm.regels) or any(koppel_vast(k) for k in vorm.koppels)
    ):
        return vorm
    n = noemer(vorm)
    if n <= 0:
        return vorm
    regels = tuple(
        replace(r, getal=pct((r.getal or NUL) / n * HONDERD), vast=False) if r.vast else r
        for r in vorm.regels
    )
    koppels = tuple(
        (
            replace(k, rekenwijze=Rekenwijze.PCT, getal=pct((k.getal or NUL) / n * HONDERD))
            if koppel_vast(k)
            else k
        )
        for k in vorm.koppels
    )
    return replace(vorm, regels=regels, koppels=koppels)
