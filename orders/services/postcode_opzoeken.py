"""Straat en plaats bij een Nederlandse postcode en huisnummer (docs/features/checkout-post.md, punt 6).

Bron: PDOK Locatieserver (open BAG-data van de overheid, geen sleutel). De browser
praat alleen met onze eigen server (`GET /api/postcode/`), dus geen nieuwe host in de
CSP. Alleen postcode en huisnummer gaan naar PDOK, nooit vrije tekst.

Waarheids-contract: fail-open. Traag (timeout 2 s), weg, rommel of niets gevonden
geeft ``None``; de klant typt dan zelf straat en plaats. Nooit een exception naar
boven. Gevonden adressen staan 30 dagen in de cache, "niet gevonden" een dag;
een fout wordt niet gecachet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import requests
from django.core.cache import cache

from core.logging import get_logger

logger = get_logger(__name__)

PDOK_URL = "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free"
TIMEOUT_S = 2
CACHE_GEVONDEN_S = 30 * 24 * 3600
CACHE_NIET_GEVONDEN_S = 24 * 3600
MAX_HUISNUMMER = 99999
_POSTCODE = re.compile(r"^\s*([1-9]\d{3})\s*([A-Za-z]{2})\s*$")


@dataclass(frozen=True)
class GevondenAdres:
    straat: str
    plaats: str


def normaliseer_postcode(postcode: str) -> str | None:
    """ "1234 ab" -> "1234AB"; geen Nederlandse postcode = ``None``."""
    match = _POSTCODE.match(postcode or "")
    return f"{match.group(1)}{match.group(2).upper()}" if match else None


def _uit_antwoord(data: Any) -> GevondenAdres | None:
    """Eerste adres met straat en plaats uit het PDOK-antwoord; rommel = ``None``."""
    docs = data.get("response", {}).get("docs", []) if isinstance(data, dict) else []
    for doc in docs if isinstance(docs, list) else []:
        straat = str(doc.get("straatnaam") or "").strip() if isinstance(doc, dict) else ""
        plaats = str(doc.get("woonplaatsnaam") or "").strip() if isinstance(doc, dict) else ""
        if straat and plaats:
            return GevondenAdres(straat=straat[:200], plaats=plaats[:100])
    return None


def zoek_adres(postcode: str, huisnummer: int) -> GevondenAdres | None:
    """Straat en plaats bij postcode + huisnummer, of ``None`` (fail-open)."""
    # audit: geen gebruikersactie - readonly opzoeking voor het adresformulier
    schoon = normaliseer_postcode(postcode)
    if schoon is None or not 1 <= huisnummer <= MAX_HUISNUMMER:
        return None
    sleutel = f"postcode-opzoeken:v1:{schoon}:{huisnummer}"
    bewaard = cache.get(sleutel)
    if bewaard is not None:
        return GevondenAdres(**bewaard) if bewaard else None
    params: list[tuple[str, str | int]] = [
        ("q", "*"),
        ("fq", "type:adres"),
        ("fq", f"postcode:{schoon}"),
        ("fq", f"huisnummer:{huisnummer}"),
        ("fl", "straatnaam,woonplaatsnaam"),
        ("rows", 1),
    ]
    try:
        antwoord = requests.get(PDOK_URL, params=params, timeout=TIMEOUT_S)
        antwoord.raise_for_status()
        adres = _uit_antwoord(antwoord.json())
    except (requests.RequestException, ValueError) as fout:
        logger.warning("postcode_opzoeken_mislukt", fout=type(fout).__name__)
        return None
    if adres is None:
        cache.set(sleutel, {}, CACHE_NIET_GEVONDEN_S)
        return None
    cache.set(sleutel, {"straat": adres.straat, "plaats": adres.plaats}, CACHE_GEVONDEN_S)
    return adres
