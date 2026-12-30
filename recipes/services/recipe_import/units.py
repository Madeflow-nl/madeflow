"""Deterministische eenheid-normalisatie voor de recepten-import.

Brengt een aangeleverde hoeveelheid + eenheid naar grammen via EEN gedocumenteerde
conversie-tabel (single source of truth), zodat de conversie traceerbaar is i.p.v.
door het model geraden. Drie klassen:

- **Exact** (massa/volume, water-dichtheid 1:1): g/kg/ml/l -> grammen, NIET onzeker.
- **Ruwe huisstandaard** (lepels): el/tl -> grammen via een vaste schatting, WEL
  onzeker (een eetlepel zout weegt meer dan een eetlepel bloem; de mens checkt).
- **Niet-meetbaar / onbekend** (kop/snufje/to_taste/piece/tekst/geen getal):
  geen grammen, WEL onzeker. Fail-closed: nooit een getal raden, nooit crashen.

De bakkers-%-berekening breekt niet: een onbekende hoeveelheid levert `None` (telt
niet mee), geen exception.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

# Exacte conversies: gram per eenheid (vloeistof met water-dichtheid 1:1).
_EXACT_GRAMS_PER_UNIT: dict[str, Decimal] = {
    "g": Decimal("1"),
    "gram": Decimal("1"),
    "gr": Decimal("1"),
    "kg": Decimal("1000"),
    "kg.": Decimal("1000"),
    "kilo": Decimal("1000"),
    "kilogram": Decimal("1000"),
    "ml": Decimal("1"),
    "cl": Decimal("10"),
    "dl": Decimal("100"),
    "l": Decimal("1000"),
    "liter": Decimal("1000"),
}

# Ruwe huisstandaarden voor bakkerstaal: geconverteerd maar onzeker (volume-naar-
# massa van een vaste stof varieert per ingredient). Bron: gangbare bakkers-
# vuistregels (~15 ml/g per eetlepel, ~5 ml/g per theelepel).
_ROUGH_GRAMS_PER_UNIT: dict[str, Decimal] = {
    "el": Decimal("15"),
    "eetlepel": Decimal("15"),
    "tbsp": Decimal("15"),
    "tl": Decimal("5"),
    "theelepel": Decimal("5"),
    "tsp": Decimal("5"),
}


@dataclass(frozen=True)
class ConversionResult:
    """Genormaliseerde hoeveelheid: grammen (of None) + of het onzeker is."""

    grams: Decimal | None
    onzeker: bool


def to_grams(amount: object, unit: str | None) -> ConversionResult:
    """Normaliseer (hoeveelheid, eenheid) naar grammen. Fail-closed, nooit crashen.

    Geen eenheid -> grammen (de default-aanname). Niet-numerieke of niet-positieve
    hoeveelheid, of een onbekende/niet-meetbare eenheid -> geen grammen + onzeker.
    """
    grams_amount = _to_positive_decimal(amount)
    if grams_amount is None:
        return ConversionResult(None, True)

    key = (unit or "g").strip().lower()
    if key in _EXACT_GRAMS_PER_UNIT:
        return ConversionResult(_quantize(grams_amount * _EXACT_GRAMS_PER_UNIT[key]), False)
    if key in _ROUGH_GRAMS_PER_UNIT:
        return ConversionResult(_quantize(grams_amount * _ROUGH_GRAMS_PER_UNIT[key]), True)
    # kop / snufje / to_taste / piece / onbekende eenheid -> niet-meetbaar.
    return ConversionResult(None, True)


def _to_positive_decimal(value: object) -> Decimal | None:
    """Een positief getal als Decimal, anders None (tekst/None/<=0 -> None)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec > 0 else None


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))
