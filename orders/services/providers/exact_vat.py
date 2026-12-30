"""Welke btw Exact bij een boeking van MadeFlow hoort te rekenen (keuze eigenaar 26 nov 2026, 2a).

MadeFlow stuurt per rekening en btw-code het bedrag inclusief; Exact rekent de btw er zelf uit
en controleert een met de hand aangepast btw-bedrag niet (ADR-0021, aanvulling teruglezen).
Wat Exact hoort te rekenen volgt uit het bedrag en het tarief achter de code waarmee verstuurd
is: bedrag x tarief / (1 + tarief), per regel op de cent. Exact rondt per regel zelf af, dus
een cent per regel is speling; meer is een btw-bedrag dat in Exact anders staat.

Het teken van het btw-bedrag van Exact is niet in een leesproef vastgelegd; daarom wordt op
grootte vergeleken, niet op teken.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from orders.services.accounting_delivery_state import sent_vat_codes
from orders.services.providers.exact_setup import current_setup

_CENT = Decimal("0.01")


def codes_for(config: Any, delivery: Any) -> dict[str, str]:
    """Per tarief de btw-code waarmee verstuurd is; zonder snapshot de huidige inrichting."""
    sent = sent_vat_codes(delivery)
    if sent:
        return sent
    return {
        rate: str(choice.get("vat_code") or "")
        for rate, choice in (current_setup(config).get("vat") or {}).items()
    }


def vat_matches(
    read_vat: dict[str, Decimal], amounts: dict[str, Decimal], codes: dict[str, str]
) -> bool:
    """Klopt de btw die Exact rekende met het verstuurde bedrag inclusief, per btw-code?

    ``amounts`` per sleutel ``rekening|code`` (wat verstuurd is), ``codes`` per tarief de code.
    Een code met geen of meer dan één tarief van MadeFlow is niet na te rekenen en telt niet.
    """
    rates: dict[str, set[str]] = defaultdict(set)
    for rate, code in codes.items():
        if code:
            rates[code].add(rate)
    expected: dict[str, Decimal] = defaultdict(Decimal)
    lines: dict[str, int] = defaultdict(int)
    for key, amount in amounts.items():
        code = key.split("|", 1)[1] if "|" in key else ""
        if len(rates.get(code, ())) != 1:
            continue
        tariff = Decimal(next(iter(rates[code])))
        expected[code] += (amount * tariff / (1 + tariff)).quantize(_CENT, rounding=ROUND_HALF_UP)
        lines[code] += 1
    for code, value in expected.items():
        exact = read_vat.get(code, Decimal("0"))
        if abs(abs(exact) - abs(value)) > _CENT * lines[code]:
            return False
    return True
