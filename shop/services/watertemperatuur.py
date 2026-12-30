"""Rekenhulp watertemperatuur (docs/features/winkelpaginas.md, "Rekenhulp watertemperatuur").

De vakmethode met de gewenste deegtemperatuur (DDT): water = 3 × deegtemperatuur − meel − ruimte
− wrijving, met een desem of voordeeg erbij gewogen naar zijn aandeel op het meel:
+ (deegtemperatuur − desem) × aandeel. Zonder desem en met de ruimte op deegtemperatuur en geen
wrijving is dat de workshopregel 2 × deegtemperatuur − meel. De wrijving is de warmte van het
kneden: met de hand ongeveer 2 °C, met een machine ongeveer 12 °C; wie het precies wil, meet hem
met een proefdeeg (``wrijving_uit_proef``). Bronnen: King Arthur Baking, "Dough temperature"
(×3 voor een direct deeg, wrijving ijken met een proefdeeg) en Wordloaf, "Desired dough
temperature" (desem gewogen naar zijn aandeel).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

DEEG_STANDAARD = Decimal("24")
RUIMTE_STANDAARD = Decimal("20")
KNEDEN: dict[str, tuple[str, Decimal]] = {
    "hand": ("Met de hand", Decimal("2")),
    "machine": ("Met een machine", Decimal("12")),
}
MEEL_MIN, MEEL_MAX = Decimal("10"), Decimal("40")
WATER_MAX = Decimal("50")
WATER_MIN = Decimal("1")


@dataclass
class Uitkomst:
    water: Decimal
    meldingen: list[str] = field(default_factory=list)
    te_koud: bool = False


def _rond(x: Decimal) -> Decimal:
    return x.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def bereken_water(
    *,
    deeg: Decimal,
    meel: Decimal,
    ruimte: Decimal,
    wrijving: Decimal,
    desem: Decimal | None = None,
    desem_aandeel: Decimal = Decimal("0"),
) -> Uitkomst:
    """Watertemperatuur in hele graden, met meldingen bij grenzen.

    ``desem_aandeel`` is de desem of het voordeeg als deel van het meel (0,25 bij 25 %).
    """
    water = 3 * deeg - meel - ruimte - wrijving
    if desem is not None and desem_aandeel > 0:
        water += (deeg - desem) * desem_aandeel
    uit = Uitkomst(_rond(water))
    if meel < MEEL_MIN or meel > MEEL_MAX:
        uit.meldingen.append(
            f"Meel van {meel} °C ligt buiten wat je met water goed opvangt (10 tot 40 °C). "
            "Laat de zak een paar uur op kamertemperatuur komen en meet opnieuw."
        )
    if uit.water > WATER_MAX:
        uit.meldingen.append(
            f"Water van {uit.water} °C is te heet: boven 50 °C help je je desem om zeep. "
            "Laat het meel eerst warmer worden, of kies een lagere deegtemperatuur."
        )
    if uit.water < WATER_MIN:
        uit.te_koud = True
        uit.meldingen.append(
            "Zo koud kan water niet. Koel het meel een nacht in de koelkast, of vervang een deel "
            "van het water door ijsblokjes en kneed korter."
        )
    return uit


def wrijving_uit_proef(
    *, gemeten_deeg: Decimal, meel: Decimal, ruimte: Decimal, water: Decimal
) -> Decimal:
    """De wrijving van jouw manier van kneden, uit een proefdeeg zonder desem."""
    return _rond(3 * gemeten_deeg - meel - ruimte - water)


def voorbeelden(
    *,
    deeg: Decimal = DEEG_STANDAARD,
    ruimte: Decimal = RUIMTE_STANDAARD,
    wrijving: Decimal = KNEDEN["hand"][1],
) -> list[tuple[int, Decimal]]:
    """Watertemperatuur bij meel van 10 tot 22 °C, voor de tabel op de pagina."""
    return [
        (m, bereken_water(deeg=deeg, meel=Decimal(m), ruimte=ruimte, wrijving=wrijving).water)
        for m in (10, 14, 18, 22)
    ]


@dataclass
class Invoer:
    """Wat de rekenhulp toont: de gebruikte waarden (met standaarden) en de uitkomst."""

    meel: Decimal | None
    ruimte: Decimal
    deeg: Decimal
    kneden: str
    wrijving: Decimal
    desem: Decimal | None
    aandeel: Decimal
    uitkomst: Uitkomst | None


def rekenhulp_invoer(form: Any) -> Invoer:
    """Uit een (on)gebonden ``WatertemperatuurForm``; zonder geldig meel geen uitkomst."""
    schoon: dict[str, Any] = form.cleaned_data if form.is_bound and form.is_valid() else {}
    kneden = schoon.get("kneden") or "hand"
    wrijving = schoon.get("wrijving")
    if kneden != "eigen" or wrijving is None:
        kneden = kneden if kneden in KNEDEN else "hand"
        wrijving = KNEDEN[kneden][1]
    ruimte: Decimal = schoon["ruimte"] if schoon.get("ruimte") is not None else RUIMTE_STANDAARD
    invoer = Invoer(
        meel=schoon.get("meel"),
        ruimte=ruimte,
        deeg=schoon.get("deeg") or DEEG_STANDAARD,
        kneden=kneden,
        wrijving=wrijving,
        desem=schoon.get("desem"),
        aandeel=schoon.get("aandeel") or Decimal("0"),
        uitkomst=None,
    )
    if invoer.meel is not None:
        invoer.uitkomst = bereken_water(
            deeg=invoer.deeg,
            meel=invoer.meel,
            ruimte=invoer.ruimte,
            wrijving=invoer.wrijving,
            desem=invoer.desem,
            desem_aandeel=invoer.aandeel / 100,
        )
    return invoer
