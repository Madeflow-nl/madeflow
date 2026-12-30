"""Welke kenmerken een productsoort krijgt, plus de T-typentabel (docs/features/winkelpaginas.md).

De soort volgt uit de categorienamen van het product; een product zonder herkenbare soort
krijgt geen sjabloon en mag vrije kenmerken hebben.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_noop

SJABLONEN: dict[str, tuple[str, ...]] = {
    "meel": ("Type", "Graan", "Ras", "Maling", "Molen"),
    "koffie": ("Land", "Regio", "Boon", "Verwerking", "Branding", "Smaak", "Zetmethode"),
    "zaden_noten": ("Land", "Ras", "Bewerking"),
    "gereedschap": ("Materiaal", "Maat", "Gemaakt door"),
}

# Volgorde telt: de eerste soort waarvan een trefwoord in een categorienaam staat, wint.
_TREFWOORDEN: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("gereedschap", ("gereedschap",)),
    ("koffie", ("koffie",)),
    ("meel", ("meel", "bloem")),
    ("zaden_noten", ("zaden", "noten", "pitten")),
)

# T-typen vergeleken (alleen bij meel), zoals in de akkoord-mockup van 2 nov 2026
# (intern plan). Het getal is het asgehalte: hoe meer van
# de buitenkant van de korrel erin zit, hoe hoger. De omschrijving is platformtekst (besluit
# 2026-11-09): de productpagina toont haar in de paginataal, de kennispagina blijft NL.
T_TYPEN: tuple[dict[str, str], ...] = (
    {
        "frans": "T45",
        "duits": "Type 405",
        "italiaans": "00",
        "omschrijving": gettext_noop("heel fijne witte bloem, gebak"),
    },
    {
        "frans": "T55",
        "duits": "Type 550",
        "italiaans": "0",
        "omschrijving": gettext_noop("witte broodbloem"),
    },
    {
        "frans": "T65",
        "duits": "Type 630 (spelt)",
        "italiaans": "0",
        "omschrijving": gettext_noop("lichte broodbloem, iets meer kleur en smaak"),
    },
    {
        "frans": "T80",
        "duits": "Type 812",
        "italiaans": "1",
        "omschrijving": gettext_noop("halfvolkoren, tussen bloem en volkoren"),
    },
    {
        "frans": "T110",
        "duits": "Type 1050",
        "italiaans": "2",
        "omschrijving": gettext_noop("lichtbruin meel"),
    },
    {
        "frans": "T150",
        "duits": "Vollkorn",
        "italiaans": "integrale",
        "omschrijving": gettext_noop("volkoren, de hele korrel"),
    },
)


# Uitleg per meting op de oogstpagina (docs/features/winkelpaginas.md, "Kennispagina's"). De
# grenzen volgen de lezing van het SPNA-rapport van oogst 2026 en gangbare normen voor baktarwe.
METINGEN: dict[str, str] = {
    "Eiwit": (
        "Hoeveel eiwit het graan bevat, waaronder de gluten die het deeg zijn rek geven. Vanaf "
        "ongeveer 11 procent bak je goed brood, 13 procent is ruim."
    ),
    "Valgetal": (
        "Hoe actief de enzymen zijn die zetmeel afbreken, in seconden. Hoe hoger, hoe rustiger. "
        "Onder ongeveer 220 seconden is het graan op het veld gaan kiemen (schot) en wordt het "
        "kruim plakkerig."
    ),
    "Zeleny": (
        "De sterkte van het gluten, gemeten als bezinking in milliliter. Hoe hoger, hoe meer "
        "het deeg kan dragen. Boven ongeveer 40 is goede baktarwe."
    ),
    "Hectolitergewicht": (
        "Wat 100 liter graan weegt. Een hoog getal betekent volle, goed gevulde korrels. Boven "
        "ongeveer 76 kilo is goed."
    ),
    "Gluten": (
        "Hoeveel natte gluten er uit het meel te wassen zijn: het netwerk dat het gas in je deeg "
        "vasthoudt. Rond 25 tot 30 procent is goede baktarwe."
    ),
    "Zetmeel": (
        "Het grootste deel van de korrel. Enzymen maken er tijdens het rijzen suikers van, het "
        "voer voor gist en melkzuurbacteriën. Tarwe zit meestal rond 65 tot 70 procent."
    ),
    "Vocht": (
        "Hoeveel water er in het graan zit. Rond 14,5 procent ligt de grens om het graan veilig "
        "te bewaren."
    ),
}


def soort_van(categorienamen: list[str]) -> str | None:
    """De productsoort uit de categorienamen, of None."""
    namen = [n.lower() for n in categorienamen]
    for soort, woorden in _TREFWOORDEN:
        if any(w in naam for naam in namen for w in woorden):
            return soort
    return None


def sjabloon_voor(categorienamen: list[str]) -> tuple[str, ...]:
    soort = soort_van(categorienamen)
    return SJABLONEN.get(soort, ()) if soort else ()


def t_typen_tabel(soort: str | None) -> tuple[dict[str, Any], ...]:
    """De T-typentabel voor de productpagina, omschrijving in de actieve taal; typenamen letterlijk."""
    if soort != "meel":
        return ()
    return tuple({**rij, "omschrijving": gettext(rij["omschrijving"])} for rij in T_TYPEN)
