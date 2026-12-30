"""Grammen en percentages van een recept zoals ze naar buiten gaan (VOOR_PO 15, 9 dec 2026).

Het recept bewaart een gram op 0,0001 g en een percentage op 7 decimalen, zodat een gewicht dat
bij N keer het recept getypt is bij N keer terugkomt. Naar buiten (detail, agent, export,
wizard) gaan ze zoals voorheen: gram op 0,01 g en percentage op 4 decimalen. Afronden bij het
tonen, niet bij het bewaren; een bestaande waarde ziet er precies zo uit als vóór de verbreding.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

GRAM = Decimal("0.01")
PROCENT = Decimal("0.0001")


def gram_tonen(waarde: Decimal | None) -> Decimal | None:
    """Een bewaarde gram op 0,01 g (``None`` blijft ``None``)."""
    return None if waarde is None else Decimal(waarde).quantize(GRAM, rounding=ROUND_HALF_UP)


def procent_tonen(waarde: Decimal | None) -> Decimal | None:
    """Een bewaard percentage op 4 decimalen (``None`` blijft ``None``)."""
    return None if waarde is None else Decimal(waarde).quantize(PROCENT, rounding=ROUND_HALF_UP)


def als_float(waarde: Decimal | None) -> float | None:
    """Voor een JSON-antwoord dat floats geeft: leeg en 0 worden ``None``, zoals voorheen."""
    return float(waarde) if waarde else None


def als_tekst(waarde: Decimal | None) -> str | None:
    """Voor een JSON-antwoord dat tekst geeft: leeg en 0 worden ``None``, zoals voorheen."""
    return str(waarde) if waarde else None


def gewicht_tekst(gram: Decimal | None) -> str | None:
    """Een gewicht als tekst zoals het receptscherm (``schermgram.js`` ``gewichtTekst``): vanaf
    1000 g in kg met drie decimalen, daaronder hele grammen en onder 20 g op een tiende; met het
    decimaalteken van de taal (klikproef 9 dec, de productowner "4a": de receptenlijst toonde "20600.00g").
    """
    from recipes.services.recipe_calc import decimaal

    if gram is None:
        return None
    g = Decimal(gram)
    if abs(g) >= Decimal("999.5"):
        return decimaal(f"{g / 1000:.3f}") + " kg"
    stap = Decimal("0.1") if abs(g) < 20 else Decimal("1")
    afgerond = g.quantize(stap, rounding=ROUND_HALF_UP)
    if afgerond == afgerond.to_integral_value():
        return f"{int(afgerond)} g"
    return decimaal(f"{afgerond}") + " g"
