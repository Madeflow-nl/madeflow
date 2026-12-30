"""Adres in één regel splitsen in straat, huisnummer en toevoeging (NL).

Zie docs/features/verzenden-per-post.md, sectie "Adres in één regel". De klant
typt "Dorpsstraat 12a" in één vak; het label van de vervoerder wil de delen los.

Waarheids-contract: nooit gokken. ``zeker`` is alleen True als de regel precies
één lezing heeft. Bij elke twijfel (geen nummer, nummer vooraan, twee losse
getallen, onbekende tekst na het nummer, een postcode als "6721SV" waar het
huisnummer hoort) is ``zeker`` False en zijn de delen een
voorstel dat de klant moet bevestigen. Een fout label kost een retourzending.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Huisnummer, dan optioneel een toevoeging: letters (a, A, bis, hs, bg, II),
# "huis", of een getal na een streepje of spatie. Geen geneste kwantoren.
_NUMMER_DEEL = re.compile(
    r"(?P<nummer>[1-9]\d{0,4})"
    r"(?:(?:\s*-\s*|\s+)?(?P<letters>[A-Za-z]{1,3}|huis|Huis|HUIS)"
    r"|(?P<scheiding>\s*-\s*|\s+)(?P<cijfers>[1-9]\d{0,3}))?"
)
_LOS_NUMMER = re.compile(r"[1-9]\d{0,4}")


@dataclass(frozen=True)
class AdresDelen:
    """Straat, huisnummer en toevoeging; ``zeker`` = precies één lezing."""

    straat: str
    nummer: str
    toevoeging: str
    zeker: bool


def _heeft_letter(tekst: str) -> bool:
    return any(c.isalpha() for c in tekst)


def _lees_nummerdeel(tekst: str) -> tuple[str, str, bool] | None:
    """Lees "12", "12a", "12 bis", "4-II", "12-3" als (nummer, toevoeging, zeker)."""
    match = _NUMMER_DEEL.fullmatch(tekst)
    if match is None:
        return None
    if match.group("cijfers"):
        # "12-3" is in NL gangbaar; "12 3" (twee losse getallen) is twijfel.
        zeker = "-" in (match.group("scheiding") or "")
        return match.group("nummer"), match.group("cijfers"), zeker
    nummer, letters = match.group("nummer"), match.group("letters") or ""
    return nummer, letters, not _lijkt_postcode(nummer, letters)


# Gangbare toevoegingen van twee letters; al het andere na vier cijfers leest als postcode.
_TOEVOEGING_TWEE_LETTERS = {"hs", "bg", "ii"}


def _lijkt_postcode(nummer: str, letters: str) -> bool:
    """Vier cijfers plus twee letters ("6721SV", "6721 SV") is eerder een postcode dan een huisnummer.

    Twijfel, geen weigering: de klant krijgt het voorstel te zien en bevestigt.
    """
    return (
        len(nummer) == 4 and len(letters) == 2 and letters.lower() not in _TOEVOEGING_TWEE_LETTERS
    )


def _straat_twijfelachtig(straat: str) -> bool:
    """Een los getal of los leesteken in de straatnaam ("Straat 12 /") is twijfel.

    "2e Kade" en "Laan 1940-1945" zijn gewone straatnamen; een los huisnummer-
    achtig getal in de straat betekent dat de regel meer dan één lezing kan hebben.
    """
    return any(
        _LOS_NUMMER.fullmatch(woord) or not any(c.isalnum() for c in woord)
        for woord in straat.split(" ")
    )


def _lezingen(regel: str) -> list[AdresDelen]:
    """Alle lezingen "straat + nummerdeel" over de spaties in de regel."""
    woorden = regel.split(" ")
    lezingen: list[AdresDelen] = []
    for i in range(1, len(woorden)):
        straat = " ".join(woorden[:i]).rstrip(",").strip()
        if not _heeft_letter(straat):
            continue
        gelezen = _lees_nummerdeel(" ".join(woorden[i:]))
        if gelezen is not None:
            nummer, toevoeging, zeker = gelezen
            zeker = zeker and not _straat_twijfelachtig(straat)
            lezingen.append(AdresDelen(straat, nummer, toevoeging, zeker))
    return lezingen


def _beste_gok(regel: str) -> AdresDelen:
    """Voorstel bij een regel zonder geldige lezing; altijd ``zeker=False``.

    Neemt het eerste losse huisnummer: staat het vooraan ("12 Dorpsstraat") dan
    is de rest de straat, anders is alles ervoor de straat en alles erna de
    toevoeging ("Dorpsstraat 12 achterom").
    """
    woorden = regel.split(" ")
    for i, woord in enumerate(woorden):
        if not _LOS_NUMMER.fullmatch(woord.rstrip(",")):
            continue
        nummer = woord.rstrip(",")
        if i == 0:
            rest = " ".join(woorden[1:])
            if _heeft_letter(rest):
                return AdresDelen(rest, nummer, "", False)
            continue
        straat = " ".join(woorden[:i]).rstrip(",").strip()
        if _heeft_letter(straat):
            return AdresDelen(straat, nummer, " ".join(woorden[i + 1 :]), False)
    return AdresDelen(regel, "", "", False)


def splits_adres_nl(regel: str) -> AdresDelen:
    """Splits een NL-adresregel; ``zeker`` alleen bij precies één lezing.

    Spaties worden genormaliseerd; de straatnaam blijft zoals getypt. Twijfel
    geeft altijd ``zeker=False`` met de beste lezing als voorstel.
    """
    # audit: geen gebruikersactie - pure functie
    schoon = " ".join((regel or "").split())
    if not schoon:
        return AdresDelen("", "", "", False)
    lezingen = _lezingen(schoon)
    if len(lezingen) == 1:
        return lezingen[0]
    if lezingen:
        eerste = lezingen[0]
        return AdresDelen(eerste.straat, eerste.nummer, eerste.toevoeging, False)
    return _beste_gok(schoon)


def voorstel_tekst(delen: AdresDelen) -> str:
    """Navraag als hele zin: "Klopt dit: Dorpsstraat 12 a?"."""
    adres = " ".join(d for d in (delen.straat, delen.nummer, delen.toevoeging) if d)
    return f"Klopt dit: {adres}?"
