"""Centrale btw-berekening: de enige plek waar btw wordt afgerond.

Canonieke methode: groepeer de grondslag per btw-tarief, sommeer per
tarief, en rond de btw in EEN keer af met ROUND_HALF_UP (per tarief over
het totaal). Niet per regel afronden en dan optellen.

Twee standen, allebei per tarief over het totaal:

- **excl** (``prices_include_vat=False``, B2B): de regelbedragen zijn excl
  btw; ``btw = som-excl x tarief``. Dit matcht Moneybird per constructie
  (Moneybird rekent zelf ``basis x tarief``, ``moneybird.py``).
- **incl** (``prices_include_vat=True``, B2C/webshop): de regelbedragen
  zijn incl btw (wat de klant betaalde); ``btw = som-incl x tarief/(1+tarief)``,
  ``basis = som-incl - btw``. Daardoor blijft het incl-totaal exact gelijk
  aan wat de klant zag (een EUR 2,00-brood blijft 2,00, niet 1,99).

Waarom hier: order, factuur, creditnota, dagomzet en de
boekhoudkoppelingen roepen allemaal deze functies aan over dezelfde
regels, in dezelfde stand. Zelfde input + zelfde functie + zelfde stand =
zelfde uitkomst, dus het 1-cent-verschil tussen order en factuur kan per
constructie niet meer ontstaan. De stand wordt bepaald via de gedeelde
helper ``orders.services.vat_mode.order_prices_include_vat``. Sluit aan op
de ROUND_HALF_UP-conventie uit ``pricing/utils.py`` en hergebruikt de
``CENTS``-constante. Zie ``docs/features/btw-afronding.md``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple

from pricing.utils import CENTS

_ZERO = Decimal("0.00")


class VatLine(NamedTuple):
    """Een grondslag-regel: een bedrag + het btw-tarief.

    Het bedrag is excl btw in de excl-stand en incl btw in de incl-stand
    (zie de module-docstring). Tarief als fractie (0.09 voor 9%, niet 9).
    Puur een leesbare alias; de functies pakken positioneel uit, dus kale
    ``(amount, rate)`` tuples werken net zo goed.
    """

    amount: Decimal
    rate: Decimal


class VatBucket(NamedTuple):
    """Per-tarief uitkomst: opgetelde grondslag + de afgeronde btw."""

    base_excl: Decimal
    vat: Decimal


def compute_vat_breakdown(
    lines: Iterable[tuple[Decimal, Decimal]],
    *,
    prices_include_vat: bool = False,
) -> dict[Decimal, VatBucket]:
    """Groepeer per btw-tarief, sommeer de bedragen, rond btw eenmalig af.

    Per tarief over het totaal, ROUND_HALF_UP - niet per regel. In de
    excl-stand (default) is het bedrag de grondslag en ``btw = som x tarief``.
    In de incl-stand (``prices_include_vat=True``) is het bedrag incl btw en
    wordt de btw eruit gehaald: ``btw = som x tarief/(1+tarief)``, ``basis =
    som - btw``. Een tarief van 0 levert btw 0 (geen deling, geen crash).
    Het resultaat is gesorteerd op tarief voor deterministische output.
    """
    sums: dict[Decimal, Decimal] = {}
    for amount, rate in lines:
        sums[rate] = sums.get(rate, _ZERO) + amount

    breakdown: dict[Decimal, VatBucket] = {}
    for rate in sorted(sums):
        total = sums[rate]
        if prices_include_vat:
            vat = (total * rate / (1 + rate)).quantize(CENTS, rounding=ROUND_HALF_UP)
            base_excl = total - vat
        else:
            base_excl = total
            vat = (total * rate).quantize(CENTS, rounding=ROUND_HALF_UP)
        breakdown[rate] = VatBucket(base_excl=base_excl, vat=vat)
    return breakdown


def compute_totals(
    lines: Iterable[tuple[Decimal, Decimal]],
    *,
    prices_include_vat: bool = False,
) -> tuple[Decimal, Decimal, Decimal]:
    """Bereken ``(total_excl, total_vat, total_incl)`` uit dezelfde regels.

    ``total_vat`` is de som van de per-tarief-btw uit
    :func:`compute_vat_breakdown` - er wordt hier NIET een tweede keer
    afgerond. Daardoor geldt altijd ``sum(breakdown.vat) == total_vat``. In
    de incl-stand is ``total_incl`` exact gelijk aan de som van de incl-regels.
    """
    breakdown = compute_vat_breakdown(lines, prices_include_vat=prices_include_vat)
    total_excl = sum((b.base_excl for b in breakdown.values()), _ZERO)
    total_vat = sum((b.vat for b in breakdown.values()), _ZERO)
    total_incl = total_excl + total_vat
    return (total_excl, total_vat, total_incl)


def allocate_pro_rata(total: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """Verdeel ``total`` naar rato van ``weights``, rest op de laatste; som sluit exact.

    Elk deel behalve het laatste is ``total x gewicht / som-gewichten``, afgerond
    ROUND_HALF_UP op centen; het laatste deel is ``total - som(eerdere delen)``.
    Daardoor geldt altijd ``sum(delen) == total`` (geen verloren of dubbele cent).
    Zelfde patroon als de order-split (``order_split._distribute_parent_total``).
    Deze afronding staat hier omdat ``pricing.vat`` de enige afrondplek is.

    Fail-closed: geen gewichten, of gewichten die samen 0 zijn bij een totaal
    ongelijk 0, geeft ``ValueError`` (geen deling door nul, geen gok).
    """
    if not weights:
        raise ValueError("allocate_pro_rata: geen gewichten om over te verdelen.")
    weight_sum = sum(weights, _ZERO)
    if weight_sum == 0:
        if total != 0:
            raise ValueError("allocate_pro_rata: gewichten zijn samen 0 bij een totaal ongelijk 0.")
        return [_ZERO for _ in weights]
    parts: list[Decimal] = []
    for weight in weights[:-1]:
        parts.append((total * weight / weight_sum).quantize(CENTS, rounding=ROUND_HALF_UP))
    parts.append(total - sum(parts, _ZERO))
    return parts


def share_of(total: Decimal, part: int, whole: int) -> Decimal:
    """``part`` van ``whole`` stuks van ``total``, ROUND_HALF_UP op centen.

    Het geheel (``part >= whole``) is exact ``total``, zonder deel-en-vermenigvuldig-cent
    (herroeping van een gekorte regel, koude blik 17 nov). Fail-closed: ``whole <= 0`` of
    ``part < 0`` geeft ``ValueError``.
    """
    if whole <= 0 or part < 0:
        raise ValueError("share_of: aantallen moeten positief zijn.")
    if part >= whole:
        return total
    return (total * part / whole).quantize(CENTS, rounding=ROUND_HALF_UP)


def rescale_line_discount(
    discount: Decimal, old_quantity: int, new_quantity: int, gross_incl: Decimal
) -> Decimal:
    """Kortingsdeel van een regel bij een ander aantal: per stuk gelijk (besluit 12 actiekorting).

    ``gross_incl`` is het ongekorte regelbedrag bij het nieuwe aantal. Het gekorte regeltotaal
    (``gross_incl - discount x nieuw/oud``) rondt ROUND_HALF_UP op centen, de korting is het
    verschil: zo betaalt de klant voor een extra stuk de gekorte stukprijs afgerond, en sluiten
    terugbetaling en restant samen exact. Nooit meer dan ``gross_incl``. Fail-closed: aantallen
    <= 0 geven ``ValueError``.
    """
    if old_quantity <= 0 or new_quantity <= 0:
        raise ValueError("rescale_line_discount: aantallen moeten positief zijn.")
    if new_quantity == old_quantity:
        return min(discount, gross_incl)
    net = (gross_incl - discount * new_quantity / old_quantity).quantize(
        CENTS, rounding=ROUND_HALF_UP
    )
    return min(max(gross_incl - net, _ZERO), gross_incl)


def vat_from_incl(incl: Decimal, rate: Decimal) -> Decimal:
    """Btw in een incl-bedrag, afgerond ROUND_HALF_UP op centen: ``incl x tarief/(1+tarief)``.

    Zo rekent Moneybird per detailregel bij ``prices_are_incl_tax`` (spike 27 sep 2026);
    de eindtoets (``orders/services/accounting_vat_check.py``) rekent daarmee het
    btw-rapport per regel na. Hier omdat ``pricing.vat`` de enige afrondplek is.
    """
    if rate == 0:
        return _ZERO
    return (incl * rate / (1 + rate)).quantize(CENTS, rounding=ROUND_HALF_UP)


#: Aantal sats in één bitcoin.
SATS_PER_BTC = Decimal("100000000")

#: Precisie van een BTC/EUR-koers: 8 decimalen, net als ``PromoRedemption.btc_eur_rate``.
BTC_RATE_PLACES = Decimal("0.00000001")


def btc_eur_rate(rate: Decimal) -> Decimal:
    """Een BTC/EUR-koers op 8 decimalen, ROUND_HALF_UP.

    BTCPay geeft soms een kruiskoers met veel meer decimalen; ongerond faalde de verzilvering
    op de modelvalidatie (koude blik 17 nov). Hier omdat ``pricing`` de enige afrondplek is;
    de koersservice en het verzilveren rekenen allebei met deze waarde.
    """
    return rate.quantize(BTC_RATE_PLACES, rounding=ROUND_HALF_UP)


def vat_on_excl(excl: Decimal, rate: Decimal) -> Decimal:
    """Btw over een excl-bedrag, ROUND_HALF_UP op centen (excl-stand van een regel)."""
    return (excl * rate).quantize(CENTS, rounding=ROUND_HALF_UP)


def percentage_of(amount: Decimal, percentage: Decimal) -> Decimal:
    """``percentage`` procent van ``amount``, ROUND_HALF_UP op centen (actiekorting)."""
    return (amount * percentage / 100).quantize(CENTS, rounding=ROUND_HALF_UP)


def sats_to_eur(sats: int, eur_per_btc: Decimal) -> Decimal:
    """Eurowaarde van ``sats`` bij koers ``eur_per_btc``, ROUND_HALF_UP op centen."""
    return (Decimal(sats) * eur_per_btc / SATS_PER_BTC).quantize(CENTS, rounding=ROUND_HALF_UP)
