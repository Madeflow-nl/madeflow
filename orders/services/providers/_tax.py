"""Gedeelde btw-tarief normalisatie voor de accounting-providers.

MadeFlow exporteert een tarief als breuk-string (Decimal(5,4), bv. "0.0900"),
terwijl de provider-mappings het als percentage bewaren (bv. "9.0"). Deze helper
brengt beide naar hetzelfde percentage-domein zodat een lookup met kleine
tolerantie matcht i.p.v. een brosse exacte string-vergelijking.

Spiegelt `orders/services/providers/snelstart.py::_normalize_rate_to_pct`.
"""

from __future__ import annotations

VAT_RATE_TOLERANCE = 0.01


def normalize_vat_rate_to_pct(value: str) -> float | None:
    """Normaliseer een tarief-string naar een percentage.

    Een waarde < 1 wordt als breuk behandeld (×100, "0.0900" -> 9.0); een waarde
    >= 1 is al een percentage ("9.0" -> 9.0); 0 blijft 0. Niet-parseerbare invoer
    (lege string, tekst) levert ``None`` zodat de caller fail-closed kan beslissen.
    """
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    return rate * 100 if 0 < rate < 1 else rate


def is_zero_vat_rate(value: str) -> bool:
    """True alleen als ``value`` parseerbaar is én binnen tolerantie van 0%.

    Niet-parseerbare invoer telt bewust als non-zero (False), zodat een caller die
    hierop fail-closed beslist een onbekend tarief niet stilletjes doorlaat.
    """
    pct = normalize_vat_rate_to_pct(value)
    return pct is not None and abs(pct) < VAT_RATE_TOLERANCE
