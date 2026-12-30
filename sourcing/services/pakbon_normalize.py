"""Pure normalisatie van een gelezen pakbonregel vóór opslag (pakbon-intake hardening C3).

De AI-extractie is een VOORSTEL: soms staat de hoeveelheid/inhoud of een bio-woord in de
productnaam i.p.v. in het juiste veld. Deze helper schoont dat conservatief op:

- alleen LEGE doelvelden vullen (nooit overschrijven wat de AI al goed plaatste);
- bio kan alleen AAN (een bio-woord in de naam of document-bio zet ``is_organic`` True;
  een al herkende bio gaat nooit naar False);
- dubbelzinnig (meerdere getallen, een 'x'-vermenigvuldiging) -> niet gokken maar als
  ``zeker=False`` markeren, zodat de bakker het ziet.

Geen model-mutatie: in -> uit is een nieuwe ``PakbonRegel`` (frozen). Eieren blijven stuks;
er wordt nooit naar kg omgerekend.
"""

from __future__ import annotations

import re
from dataclasses import replace

from sourcing.services.pakbon_extract import PakbonRegel

# Langste term eerst, zodat 'biologisch' niet half als 'bio' blijft staan.
_BIO_TERMEN = ("biologisch", "demeter", "skal", "eko", "bio")

_GEWICHT_EENHEDEN = {"kg": "kg", "g": "g", "gram": "g", "l": "l", "ml": "ml"}
_STUKS_EENHEDEN = {"st": "stuks", "stk": "stuks", "stuk": "stuks", "stuks": "stuks"}

_GETAL = r"\d+(?:[.,]\d+)?"
_EENHEDEN = "kg|gram|g|ml|l|stuks|stuk|stk|st"
# Een getal+eenheid-token ('25kg', '30 st'); niet midden in een woord.
_TOKEN_RE = re.compile(rf"(?<![A-Za-z]){_GETAL}\s*(?:{_EENHEDEN})(?![A-Za-z])", re.IGNORECASE)
_MULTIPLIER_RE = re.compile(rf"{_GETAL}\s*[x×]\s*{_GETAL}", re.IGNORECASE)
# Dezelfde vermenigvuldiging mét de maat erachter ('6 x 1 ltr'), om die maat uit de naam te
# halen zodra de velden hem al dragen. Staat los van _EENHEDEN, want dat bepaalt de
# alias-sleutel (canonieke_sleutel) en die mag niet verschuiven voor bestaande aliassen.
_MULTIPLIER_MAAT_RE = re.compile(
    rf"{_GETAL}\s*[x×]\s*{_GETAL}\s*(?:kg|kilo|gram|gr|g|ml|cl|dl|ltr|liter|lt|l|stuks|stuk|stk|st)?\b",
    re.IGNORECASE,
)
_LOSSE_GETAL_RE = re.compile(_GETAL)
_SPLIT_RE = re.compile(rf"({_GETAL})\s*([A-Za-z]+)")


def _to_float(getal: str) -> float:
    return float(getal.replace(",", "."))


def _strip_bio(naam: str) -> tuple[str, bool]:
    """Haal bio-woorden uit de naam; geef de schone naam + of er bio gevonden is."""
    gevonden = False
    for term in _BIO_TERMEN:
        patroon = re.compile(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", re.IGNORECASE)
        if patroon.search(naam):
            gevonden = True
            naam = patroon.sub(" ", naam)
    return naam, gevonden


def canonieke_sleutel(naam: str) -> str:
    """Robuuste match-sleutel voor een leverancier-product.

    Strip bio-woorden en getal+eenheid-tokens en laat alleen kleine letters/cijfers over.
    Zo matchen lichte naamvariaties ('Tarwebloem BIO 25kg' / 'tarwebloem') op dezelfde
    sleutel zonder een riskante fuzzy-gok. Leeg als er na het strippen niets overblijft.
    """
    naam, _ = _strip_bio(naam)
    naam = _TOKEN_RE.sub(" ", naam)
    return re.sub(r"[^a-z0-9]+", "", naam.lower())


def normaliseer_regel(regel: PakbonRegel, *, document_bio: bool = False) -> PakbonRegel:
    """Schoon één gelezen pakbonregel op; geef een nieuwe ``PakbonRegel`` terug."""
    naam, bio_in_naam = _strip_bio(regel.ruwe_naam)
    is_organic = regel.is_organic or bio_in_naam or document_bio

    hoeveelheid = regel.hoeveelheid
    eenheid = regel.eenheid
    inhoud_per_stuk = regel.inhoud_per_stuk
    inhoud_eenheid = regel.inhoud_eenheid
    zeker = regel.zeker

    multiplier = _MULTIPLIER_RE.search(naam)
    if multiplier is not None and regel.stuks_per_colli is None:
        # '6 x 10 st' is te dubbelzinnig om een getal uit te kiezen -> niet gokken.
        zeker = False
    elif multiplier is not None:
        # Prompt v2 leest de A apart uit: het veld is nu de bron, dus de maat mag uit de
        # naam en de regel is niet langer dubbelzinnig.
        naam = _MULTIPLIER_MAAT_RE.sub(" ", naam)
    else:
        tokens = list(_TOKEN_RE.finditer(naam))
        if tokens:
            laatste = tokens[-1]
            split = _SPLIT_RE.match(laatste.group(0).strip())
            getal = _to_float(split.group(1)) if split else None
            eenheid_ruw = split.group(2).lower() if split else ""
            if getal is not None and eenheid_ruw in _GEWICHT_EENHEDEN and inhoud_per_stuk is None:
                inhoud_per_stuk = getal
                inhoud_eenheid = inhoud_eenheid or _GEWICHT_EENHEDEN[eenheid_ruw]
                naam = naam[: laatste.start()] + naam[laatste.end() :]
            elif getal is not None and eenheid_ruw in _STUKS_EENHEDEN and hoeveelheid is None:
                hoeveelheid = getal
                eenheid = eenheid or _STUKS_EENHEDEN[eenheid_ruw]
                naam = naam[: laatste.start()] + naam[laatste.end() :]

    naam = re.sub(r"\s+", " ", naam).strip()

    # Blijft er een los getal in de naam staan? Dan is de regel dubbelzinnig: markeren.
    if _LOSSE_GETAL_RE.search(naam):
        zeker = False

    return replace(
        regel,
        ruwe_naam=naam,
        is_organic=is_organic,
        hoeveelheid=hoeveelheid,
        eenheid=eenheid,
        inhoud_per_stuk=inhoud_per_stuk,
        inhoud_eenheid=inhoud_eenheid,
        zeker=zeker,
    )
