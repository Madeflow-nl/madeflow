"""Takken voor een recept per batch (V-batch). Zuivere functies op de vorm.

Batch en aantal stuks per batch liggen vast; het stuksgewicht volgt altijd uit
``batch_yield.stuksgewicht_uit`` (de enige formule, ook in ``derive_final_weight``).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal

from recipes.services.calc.pas_toe.stuk import stuk_volgt
from recipes.services.calc.pas_toe.vorm import (
    BATCH_NODIG,
    Geweigerd,
    Vorm,
    ZetAantal,
    ZetPerBatch,
)
from recipes.services.calc.verlies import verliesfactor


def zet_aantal(vorm: Vorm, w: ZetAantal) -> Vorm | Geweigerd:
    """V-batch: het aantal stuks per batch wijzigt, de batch blijft, het stuksgewicht volgt."""
    if w.aantal < 1:
        return Geweigerd("V-batch", "Een batch geeft minimaal 1 stuk.")
    if w.aantal == vorm.aantal:
        return vorm
    return stuk_volgt(replace(vorm, aantal=w.aantal))


def zet_per_batch(vorm: Vorm, w: ZetPerBatch) -> Vorm | Geweigerd:
    """Per batch aan: het stuksgewicht wordt afgeleid. Uit: de batch en het stuk blijven staan."""
    if w.aan == vorm.per_batch:
        return vorm
    if not w.aan:
        return replace(vorm, per_batch=False)
    if not vorm.batch_g:
        return Geweigerd("V-batch", BATCH_NODIG)
    return stuk_volgt(replace(vorm, per_batch=True))


def batch_uit_stuk(
    aantal: int, stuk: Decimal, productieverlies: Decimal, bakverlies: Decimal
) -> Decimal:
    """Een oud stuksgewicht als batch: aantal x stuk x verliesfactor op 0,01 g (R16c).

    ``derive_final_weight`` andersom, voor schrijvers zonder scherm (aanmaken, een oud
    exportbestand) die nog een stuksgewicht krijgen: zij zetten de batch (``ZetBatch``) en het
    stuk volgt, zodat geen schrijver een eigen som heeft.
    """
    batch = Decimal(aantal) * Decimal(stuk) * verliesfactor(productieverlies, bakverlies)
    return batch.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
